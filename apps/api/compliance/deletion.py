"""DPDP erasure REQUEST path — the producer for `execute_deletion_request`
(SEC-COMP §4, FLOWS §9).

`apps/workers/retention.execute_deletion_request` has always worked and has always been
registered in `WorkerSettings.FUNCTIONS`, but nothing in the repository inserted a
`deletion_requests` row or queued the job, so the DPDP erasure right — the one
obligation whose whole point is that a person can *invoke* it — could not be exercised
at all. This module is the missing half. It does three things and refuses to do a
fourth:

1. **Writes the row and queues the job in ONE transaction.** The row goes to
   `deletion_requests` (RLS-scoped) and the job goes to `outbox_messages` through
   `enqueue_outbox`, both on the caller's session. That is the transactional outbox
   (BACKEND-PATTERNS §4) and it is load-bearing here rather than decorative: a row with
   no job is a promise nobody kept — a request that sits `pending` forever while the
   client believes an erasure is running — and a job with no row is untraceable, because
   the worker resolves the subject *from* the row and would find nothing to erase or
   certify. Enqueuing to ARQ directly from the handler would produce exactly one of
   those two failures on every rollback.

2. **Is idempotent on (tenant, subject) restricted to OPEN requests** — i.e.
   `phone_e164 = :phone AND completed_at IS NULL`, under RLS so `tenant_id` is implied.
   The key is deliberately NOT "this subject, ever". Erasure is not a terminal state for
   a phone number: the same person can call the same client again next month and
   generate fresh personal data, and DPDP §12 lets them exercise the right again over
   it. A forever-key would make the second genuine request unanswerable — a compliance
   bug wearing a safety feature's clothes. What must never happen twice is a *queued,
   unexecuted* erasure: a support agent double-clicking, or two staff filing the same
   caller's request an hour apart, must converge on one certificate. Restricting the key
   to open requests is exactly that statement and no more.

   The check-then-write runs under `pg_advisory_xact_lock` on the same key, for the
   reason `billing/service.lock_tenant_credits` spells out: without it two concurrent
   requests both read "no open request" under READ COMMITTED and both insert. Migration
   e2c47b90d5a1 added the partial unique index on `(tenant_id, phone_e164) WHERE
   completed_at IS NULL`, so that is now a database fact rather than a convention, and
   the lock demotes to belt-and-braces: it still serialises the two requesters so the
   loser receives the WINNER'S request (`already_open=True`) instead of an integrity
   error, which is what this surface should return. A caller who forgets the lock now
   gets a refusal from Postgres rather than a second certificate.

   The dedupe reads `phone_e164` rather than `subject_ref` deliberately: it is the index's
   own key, so the lookup and the constraint cannot drift apart, and an OPEN request
   always carries the number (a CHECK, see below).

3. **States what the erasure cannot do** (`ERASURE_LIMITATIONS`), because the client
   hands this to a data principal and an overclaiming certificate is worse than a candid
   one — the same reasoning that makes the worker record `engine_deletion` as
   `unconfirmed` rather than asserting it.

The fourth thing, refused: `deletion_requests.scope` is written as the constant `"all"`
and is NOT taken from the caller. The worker ignores the column entirely — it erases
everything it can reach for that number — so accepting `scope: "transcripts_only"` from
an API client would record a promise nothing in the system keeps.

---

**A conflict in our own documents, now RESOLVED as a deferral (SEC-COMP §4).**

SEC-COMP §4 describes the erasure workflow as covering "calls/turns/leads/**recordings**
… covers our object storage AND engine copies", and the same section imposes a **90-day
minimum retention of call recordings**, a floor the codebase treats as binding in two
places (`retention_policies` has a DB CHECK, and `apply_retention` refuses to act below
`RECORDING_FLOOR_DAYS`). For a recording less than 90 days old those instructions once
appeared to point in opposite directions: erase it on request, or hold it for the floor.

**THE FLOOR IS OURS, NOT A STATUTE'S, AND NOTHING HERE MAY SAY OTHERWISE.** This module
once told a data principal that the 90 days were "the period Indian telecom rules require
call recordings to be retained for". No primary source for such a rule has been produced:
SEC-COMP §4 records that TRAI's 90-day figure in the TCCCPR framework is the opt-out
cooling period before a sender may seek fresh consent, and that the two-year archive of
commercial records is Unified Licence clause 39.20, which binds LICENSEES rather than a
telemarketer. So the floor stays — it is conservative, it is enforced, and moving it is
counsel's call — but every sentence that leaves this system describes it as CALEVATE'S
POLICY. Asserting a legal basis we cannot cite is not a conservative error: DPDP §8(7)
makes retaining personal data on a basis that does not exist a storage-limitation breach
in its own right, so the false citation is itself the exposure (hard rule 11).

SEC-COMP §4 has settled it, and the settlement is a DEFERRAL rather than a refusal, on
DPDP §12(3)'s own terms: erasure is owed "unless retention ... is necessary for compliance
with any law", so a retention obligation POSTPONES an erasure rather than cancelling it. So
`execute_deletion_request` clears `calls.recording_url` immediately at any age (nothing in
our system can reach the audio thereafter), destroys the audio bytes outright once they are
past the floor, and for audio still inside the 90-day floor writes a row to
`recording_erasure_holds` carrying a lawful `erase_after` — the earliest instant the floor
permits destruction — which the retention sweep honours automatically without a second
request (migration `9c1d3e7a05f4`).

**A CALL MAY HAVE TWO RECORDINGS AND ALL OF THAT APPLIES TO BOTH (D-533).** A caller who
asked for a person was handed to one, and the voice platform records that second leg as an
object of its own — the half of the conversation a member of the client's staff actually
had. It is copied into our bucket like the first (`calls.transfer_recording_url`), and
`retention._erase_recordings` reads BOTH columns, so both are destroyed in the same
statement or deferred to the same schedule and both are counted in the certificate's own
numbers. Nothing here needed a second mechanism: the hold row was already keyed per OBJECT,
not per call. The alternative — erasing the AI half and leaving the human half — would have
issued a certificate saying the recording was destroyed while a recording of the same person
sat in the bucket, which is the precise failure this whole notice exists to avoid.

`ERASURE_LIMITATIONS` and `ERASURE_EXCEPTIONS` state
that position — in the reader's own terms, citing DPDP rather than our own filenames, and
naming the floor as Calevate's policy (see `ErasureLimitation`) — so whoever hands the
certificate to a data principal is describing a scheduled destruction with a stated date,
not standing on an open question.

An earlier version of this notice told the data principal the audio was "removed by the
object-store lifecycle rule, which is floored at 90 days". That sentence described a
mechanism nobody has built. SEC-COMP §4 now records what `infra/object-lifecycle/`
actually is: a bucket-wide backstop (`recordings/` expire at 120 days, D-668), static and
prefix-scoped, which *cannot* follow a per-tenant `retention_policies` row — "no
per-tenant mechanism deletes recording bytes". A certificate that hands someone a
deletion date derived from a rule that does not delete on that clock is exactly the
overclaim this register exists to prevent, so the notice now says the audio is not
deleted by the request at all and must be confirmed removed in writing. That is a
WIDENING of the stated limitation, which is what SEC-COMP §4 permits ("do not narrow the
certificate's limitations text"); the erasure BEHAVIOUR is untouched.

---

**A second gap, disclosed and then closed on both halves it owned: the knowledge base.**

Migration `842ba923796d` created `kb_sources`/`kb_documents` and said that provider-side
ids live in `kb_documents.meta`, "which is also what lets a DPDP erasure prove it removed
both copies" — prose that `kb/models.py`, `kb/service.py`, DATA-MODEL §7 and BUILD-LOG
§18 all repeat. For a long time no erasure removed either copy and no retention period
reached them: this module's worker did not name those tables, nothing in the repository
deleted a `kb_documents` row (publishing a new version archives the old `kb_sources` row
and leaves its chunks intact), and `retention_policies.data_category` admitted only
`recording|transcript|lead|consent_log`. A client's uploaded knowledge was kept
indefinitely, every version of it, and the certificate's only honest move was to say so
(`KB_OUTCOME = "not_searched"`).

D-179 closes the two halves that were engineering rather than judgement, and the entry is
now a NARROWER limitation than it was — which is the direction SEC-COMP §4 does not permit
lightly, so both halves are mechanisms and not wording:

* **A clock.** `retention_policies.data_category` gained `kb` (migration c4d1f7b83e26).
  The nightly sweep deletes SUPERSEDED and REJECTED versions past the tenant's TTL, never
  the live one, and never one the engine still holds a handle for.
* **A search.** `execute_deletion_request` now looks for the subject's number in the
  tenant's knowledge documents — digits-normalised, because a client pastes "98765 43210"
  and never an E.164 string — and records the count in the proof.

What is still NOT done, and the register says it in the words a data principal reads: the
content is not CHANGED. Deleting a line out of a live price list would silently change
what the agent says on the next call, we cannot tell a caller's callback number from the
shop's own landline, and the voice platform holds its own copy of the live version. So the
certificate hands the client a number and names the manual step, which is a task rather
than the shrug "not searched" was. `tests/kb_retention_test.py` holds all of it.

**Permission: `org:manage`.** Owner-only in the client realm, operator/superadmin in the
admin realm. It is a member of `MUTATING_PERMISSIONS`, and until D-587 that ALSO meant an
impersonating admin was refused it — which was the point. The subject-access export next
door explicitly rejected `org:manage` *because* being mutating would block an
impersonating admin from a harmless read; erasure is the mirror image, and an admin
"viewing as client" triggering an irreversible destruction of that client's records is
precisely what read-only impersonation existed to prevent.

⚠ **D-587 MADE `org:manage` WRITABLE IN A VIEW-AS SESSION, SO THAT REFUSAL NO LONGER
FOLLOWS FROM THE PERMISSION AND IS NOW ITS OWN LOCK**: `deletion_routes.request_erasure`
calls `core/auth.assert_view_as_may(principal, "compliance.erasure_request")`, whose
ground is recorded in `rbac.VIEW_AS_WITHHELD_ACTS`. The argument above is unchanged and is
why the act is on that list; what changed is that it had to be written down as a rule
rather than inherited from one. `calls:read_raw` (the export's permission) is still
disqualified for the mirror reason: it is not mutating, so gating erasure on it would put
an irreversible act behind a permission every reader holds. `staff` holds neither and
should not — deleting the client's records is not a shift-worker decision.

Reading a status is `org:read` instead, deliberately looser: the response carries no
personal data (a `subject_ref` hash, timestamps, and a proof made of hashes and counts),
"has this been done?" is the question support gets asked, and an admin who may not
*cause* an erasure should still be able to *confirm* one. Read-as, never act-as.

Nothing here filters on `tenant_id` in SQL — the session's transaction carries
`app.tenant_id` and RLS does the isolation (hard rule 1). `tenant_id` is taken as an
argument so the caller's scope is explicit at the call site and can be logged.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.compliance.audit import write_audit
from apps.api.compliance.export import subject_ref
from apps.api.core.context import Principal
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from apps.api.forwarding.service import published_numbers
from apps.api.reliability.service import enqueue_outbox, enqueue_outbox_once

log = get_logger(__name__)

# The ARQ function name registered in `apps/workers/settings.FUNCTIONS`. The outbox
# dispatcher publishes `job` verbatim, so this string IS the contract with the worker.
DELETION_JOB = "execute_deletion_request"
# Queue name, matching every other outbox producer.
# Written, never accepted from a caller — see the module docstring.
DELETION_SCOPE = "all"

STATUS_PENDING = "pending"
STATUS_COMPLETED = "completed"

# Calevate's own recording-retention floor (SEC-COMP §4) — see the docstring above for why
# this is NOT described as a TRAI or "Indian telecom" requirement anywhere a client or a
# data principal can read. Duplicated from `apps/workers/retention.RECORDING_FLOOR_DAYS`
# rather than imported, for the reason `infra/object-lifecycle/apply_lifecycle.py`
# duplicates it too: the API has no business importing a worker module — with its
# session factory and its sweep SQL — in order to print a number into a sentence.
# `tests/erasure_certificate_test.py` pins the two together so they cannot drift.
RECORDING_FLOOR_DAYS: Final = 90

# The key the erasure job writes into the stored proof's `scope`: how many recordings
# this request collided with the floor over. Spelled the same in both halves —
# `apps.workers.retention.FLOOR_COUNT_KEY` duplicates it deliberately (neither package
# imports the other), and the tests on each side pin the two spellings together.
#
# ABSENT IS NOT ZERO on this field, and the distinction is the whole reason it is
# nullable. A recorded `0` is the claim "no recording was inside the window"; a MISSING
# key means the proof was written before the job recorded it, and hard rule 4 forbids
# back-filling those rows to say otherwise. So the certificate reports the two states in
# different words — see `deletion_proof._floor_sentence`.
FLOOR_COUNT_KEY: Final = "recordings_within_trai_floor"

# The other two facts the proof records about the audio, duplicated from
# `apps.workers.retention` for the reason above and pinned to it by
# `tests/recording_erasure_test.py`:
#
#   `recordings_destroyed`   how many audio files the request actually destroyed — the
#                            ones past the floor, where no law required their retention.
#   `recording_hold_until`   the ISO instant the LAST deferred one is destroyed on, or
#                            null when nothing was deferred.
#
# ABSENT IS NOT ZERO on both, for the same reason it is not zero on the floor count: no
# proof written before the recording bytes were reachable carries them, and hard rule 4
# forbids back-filling those rows.
DESTROYED_COUNT_KEY: Final = "recordings_destroyed"
HOLD_UNTIL_KEY: Final = "recording_hold_until"

# The one exception the floor count belongs to. Matched on the outcome rather than on a
# list index so that reordering the register cannot silently attach the count to the
# wrong statement.
FLOOR_OUTCOME: Final = "retained_under_legal_floor"

# The knowledge-base entry's outcome, for the same reason: `tests/kb_retention_test`
# finds it by verdict, not by position. It was `not_searched` until D-179 and is now
# `searched_not_erased`, which is a NARROWER limitation and therefore had to be earned
# rather than reworded: the erasure now runs a digits-normalised search of the tenant's
# knowledge documents for the subject's number and reports the count, and what it still
# does not do is CHANGE that content. See the register entry for what the client is told
# and `retention._search_knowledge_base` for why deleting would be the wrong move.
KB_OUTCOME: Final = "searched_not_erased"

# How many knowledge documents mentioned the subject, as the worker records it in the
# proof's `scope`. Duplicated from `apps.workers.retention.KB_MATCH_KEY` exactly as the
# three keys above are, and pinned to it by `tests/kb_retention_test.py`.
#
# ABSENT IS NOT ZERO, and here the distinction is load-bearing in a way it is not
# elsewhere: every proof written before D-179 carries no key at all, and rendering that
# as `0` would tell a data principal "we searched your client's knowledge base and found
# nothing" about an erasure that never searched it.
KB_MATCH_KEY: Final = "knowledge_base_documents_matched"

# HOW MANY SEARCHABLE PROJECTIONS OF THIS PERSON'S WORDS WERE DESTROYED, and how many
# remembered facts about them went with them (D-503). Duplicated from
# `apps.workers.retention.CALLER_VECTOR_KEY` / `CALLER_MEMORY_KEY` exactly as the four keys
# above are, and for the same reason — neither package may import the other.
#
# They are on the certificate rather than in a sentence alone because a vector is the one
# copy of a caller's words that nobody can read and nobody would miss: an erasure that
# destroyed the transcript and left the embedding would produce a certificate that is true
# in every field it states and false in the only field it does not.
#
# ABSENT IS NOT ZERO. Every proof written before `caller_chunks` existed carries neither
# key, and a rendered `0` would tell a data principal "we looked in the vector store and
# there was nothing" about an erasure that could not look — `deletion_proof._caller_sentence`
# says the two states in two different sentences.
CALLER_VECTOR_KEY: Final = "caller_vectors_erased"
CALLER_MEMORY_KEY: Final = "caller_memories_erased"

# HOW MANY OF THIS ACCOUNT'S CALL RECORDS NO ERASURE CAN EVER REACH, because the party
# we would match a request against was never learned. `calls.from_e164` is nullable and
# its index is PARTIAL on `IS NOT NULL`, so a call whose caller the network withheld or
# whose calling party was not passed to us
# carries the transcript and the recording of a real person under no number at all — and
# `execute_deletion_request`'s three predicates are all numbers.
#
# It is a TENANT-WIDE count and not this subject's, which is the only honest form it can
# take: if we could tell which of those calls were theirs we would have erased them. So
# the certificate reports the size of the unreachable set and names the manual step,
# rather than reporting a zero it cannot stand behind.
#
# Duplicated in `apps.workers.retention` for the reason the five keys above are — neither
# package may import the other — and pinned to it by `tests/erasure_subjectless_call_test`.
#
# ABSENT IS NOT ZERO. Every proof written before this count existed carries no key, and a
# rendered `0` would tell a data principal the account holds no unattributable calls when
# nothing counted them.
UNIDENTIFIED_COUNT_KEY: Final = "calls_without_an_identifiable_party"

# How many dials to this person the voice platform had booked and not yet connected when
# the erasure ran, each asked to be called off by the recall job after commit (D-807,
# `dnc_recall.enqueue_erasure_recall`). The certificate says "asked", never "cancelled":
# the platform's answer arrives after the certificate is written. Duplicated in
# `apps.workers.retention` for the reason the keys above are, pinned by
# `tests/erasure_certificate_test`. ABSENT IS NOT ZERO: proofs before D-810 carry no key.
RECALLED_DIALS_KEY: Final = "booked_dials_recall_requested"

#: Calls no phone number can match, because neither party was ever recorded on them.
#:
#: Its own outcome word rather than the `by name` entry's `not_reachable_without_the_number`
#: — they are different failures and a reader must be able to tell them apart, and
#: `deletion_proof` attaches counts BY OUTCOME so two entries sharing a value would hand
#: one count to both. `by name` is about a SENTENCE inside a record we did reach; this is a
#: whole call record — its transcript, its summary and the pointer to the audio — that no
#: request can locate at all.
UNIDENTIFIED_OUTCOME: Final = "unidentified_caller_not_matchable"

#: THE VOICE PLATFORM THAT RUNS THE CALL. Our record of the call (call row, turns, outcome)
#: is in our database and the erasure reaches it. ThinnestAI deletes one call's recording,
#: transcript, summary and collected fields on request (`snapshots/2026-10-15/pages/
#: api-reference/post-call/delete-call-content.md:443-533`), so every erasure asks it per
#: call, in whichever workspace holds the call (D-798). `DELETE /contacts/{id}` is
#: workspace-wide, so the person's contact entry is erased only in the client's own
#: workspace (D-691). Asked after the erasure commits, through the outbox; the proof's
#: `voice_platform` sentence and the `voice_engine` task carry the outcome.
#:
#: The PROOF's `engine_deletion: "unconfirmed_pending_vendor_api"` is a separate, durable
#: wire token and is not renamed (hard rule 4 forbids back-filling proofs already issued).
#: This value is the REGISTER's, rendered fresh on every read, so changing it changes
#: `limitations_version` and nothing stored.
ENGINE_OUTCOME: Final = "deletion_requested_per_call"

#: The speech and language processors, which the register did not name at all until D-433.
#: Sarvam receives the call audio and the RAW transcript (the first post-call extraction
#: reads it un-redacted); Azure OpenAI receives the caller's conversation turn by turn.
#: Neither has an established retention period or deletion route in this tree — Sarvam's
#: is UNKNOWN and Azure's is REPORTED — and a register that lists what an erasure could
#: not reach while omitting two processors that hold the conversation is misleading by
#: omission, which is the one thing this register exists to prevent.
PROCESSOR_OUTCOME: Final = "not_reached_no_api"

#: A backup taken before the erasure still holds the record until the window closes. Its
#: own outcome word rather than `retained_as_record`: nothing is being KEPT here as a
#: matter of policy — the record is gone from every live system, and what remains is a
#: bounded lag in a medium that must not be edited. A client reading the certificate
#: needs to tell "we hold this deliberately" from "this expires shortly".
BACKUP_OUTCOME: Final = "expires_with_backup"

#: THE TELEPHONE CARRIER, where the call's audio terminates: ThinnestAI's, or the client's
#: own phone company for a number the client brought. We hold no account with it, so no
#: route of ours deletes what it keeps. Its own word rather than `PROCESSOR_OUTCOME`, which
#: is the speech and language vendors' single entry.
TELEPHONY_OUTCOME: Final = "not_reached_no_carrier_api"


@dataclass(frozen=True, slots=True)
class ErasureLimitation:
    """One thing an erasure does NOT destroy, in the form the certificate carries it.

    Written for a reader who has no access to this codebase — a data principal, a
    support agent, a regulator — so `what` names a thing rather than a table, `why` is
    a paragraph they can act on, and `authority` cites the rule by section so the claim
    can be checked against the source rather than taken on our word.

    **`authority` MAY ONLY CITE SOMETHING THE READER CAN OPEN**, and that is a
    correction. The certificate renders on the client's own data-rights screen
    (`app/c/[slug]/data-rights`), so these strings were reaching a business owner and,
    through them, a data principal and a regulator — while citing `SECURITY-COMPLIANCE
    §4`, `docs/evidence/subprocessor-erasure-reach.md`, `OPERATIONS §2 gate 12(f)`,
    `docs/LEGAL-SURFACE.md` DP-11, "hard rule 4" and a migration revision. None of those
    is a document that reader has, which turns a citation meant to be CHECKABLE into an
    appeal to a source they must take on trust — the opposite of the field's purpose.
    A statute, a published vendor page and "this is our own policy, and we set it" are
    all checkable; our own filenames are not. Where an entry rests on an internal
    document, the plain statement goes in `authority` and the internal pointer goes in a
    comment above the entry, where the person who maintains it reads.

    `keyword` is not part of the document. It is the anchor that pins this entry to the
    prose sentence at the same index in `ERASURE_LIMITATIONS`: two lists that say the
    same thing drift, and the pairing test is what stops one of them being widened
    while the other quietly stays narrow.
    """

    what: str
    keyword: str
    outcome: str
    why: str
    authority: str


#: How long a backup can still contain a record this request erased.
#:
#: NOT a policy set here — it is `infra/backup/README.md` §"Retention": R2 point-in-time
#: via `wal-g delete retain FULL 35` (production's only chain, D-927; the offsite dumps,
#: if ever installed, are pruned on the same clock by `rclone delete --min-age 35d`). That
#: file already reasons about this exact consequence: "every extra day of retention is an
#: extra day in which an erasure request cannot fully reach our data", and 35 is the
#: smallest window that still covers the longest routine reason to restore.
#:
#: It is a constant HERE because the certificate now states it to a data principal, and a
#: number quoted in prose that must match an ops runbook is the drift class D-103 exists
#: for. If the runbook's window changes, this changes with it.
BACKUP_WINDOW_DAYS = 35


# What the erasure does NOT do. Shipped with every response on this surface AND written
# into the certificate itself (`deletion_proof.certificate`), because the client forwards
# the certificate to a data principal and a document that quietly overclaims is the
# failure mode DPDP's "erasure with proof" wording exists to prevent.
#
# Index-aligned with `ERASURE_EXCEPTIONS` below. Adding a limitation means adding both.
ERASURE_LIMITATIONS: tuple[str, ...] = (
    "Call recordings: the pointer to the audio is cleared immediately, so nothing in "
    "this system can reach, play or export it. The audio files themselves are destroyed "
    "by this request too, EXCEPT any that are still inside the "
    f"{RECORDING_FLOOR_DAYS}-day floor Calevate applies to call recordings as a matter "
    "of its own platform policy. Those are not destroyed early and they are not kept "
    "indefinitely either: each one is scheduled, and the "
    "certificate states the date the last of them is destroyed on. Calevate has decided "
    "that a request does not destroy an under-age recording early, and the voice "
    "platform's copy of one is asked deleted only once Calevate holds its own.",
    "The consent records for these calls are retained, and they carry the caller's "
    "number. They are the append-only proof that the calls were lawful — an entry can "
    "be added but never edited or deleted — and destroying them would remove the "
    "evidence that consent existed. So the number itself survives on that record even "
    "though it is cleared everywhere the calls are stored.",
    "The billing records for these calls are retained. They are an append-only ledger "
    "of minutes and money carrying no personal data, and deleting them would silently "
    "rewrite a closed billing period.",
    "This erasure finds records BY THE NUMBER you gave. Where a record names the person "
    "only by NAME — a first name typed into a note, a question asked about them without "
    "their number in it — there is no number in it for this request to match, so it is "
    "not reached. What that covers is narrow: the places where free text is stored have "
    "identifiers stripped out of them before they are saved, so what could remain is a "
    "sentence with a name in it and no phone number, email address or ID beside it. Those "
    "records are not used to contact anyone and they are not kept indefinitely — they "
    "expire on their own retention clock, and every one of them is destroyed if this "
    "business closes its account. We do not search free text for a person's name because "
    "a name is not unique: matching one would delete other people's records belonging to "
    "everybody who shares it.",
    "Some calls reach this account with NO caller number on them at all — the caller "
    "withheld it, or the telephone network did not pass one we could read. Those calls "
    "are still recorded and still transcribed, so a person's words and the sound of "
    "their voice are on file under no number. This request cannot reach them, because "
    "the only thing it has to match on is the number you gave: if one of those calls was "
    "yours, nothing here can tell. The certificate states how many such calls this "
    "business holds rather than reporting them as nothing. Identifying one is a manual "
    "step — somebody at the business has to recognise the caller from the recording and "
    "give us the number — and once they do, a second request for that number erases the "
    "call like any other. They are not kept indefinitely: they expire on this business's "
    "own retention clock and every one of them is destroyed if the account is closed.",
    "Anything a person at the client TYPED into Calevate's assistant about this caller "
    "is erased where it names their number, but not where it names them by NAME. The "
    "assistant stores what was typed with phone numbers already replaced by placeholders, "
    'and this erasure is keyed on a number — so a question such as "what did this '
    "caller want?\" asked using the person's name is not something a number can find. "
    "Nothing here is used to contact anyone, and the assistant's own working notes expire "
    "on their own schedule whether or not an erasure is requested.",
    "Call rows survive with their personal fields cleared rather than being deleted, so "
    "the minutes that were billed stay countable.",
    "The conversation itself runs on a third-party voice platform. Calevate's own record "
    "of each call — the call itself, the transcript and the outcome — is in Calevate's "
    "database and is erased by this request. The voice platform keeps its own record of "
    "the call. Where the platform holds this business's calls in a workspace of the "
    "business's own, the person's record there is erased too, recordings included, and the "
    "certificate says the erasure was requested and where its outcome is recorded. Where "
    "it does not, the record is not deleted there — the platform's only deletion would "
    "remove the person's history for every business sharing the account — and the "
    "certificate says the copy expires with the platform plan's retention period.",
    "Two further processors handle what is said on a call and are not reached by this "
    "request either: the speech service that turns the call audio into text, and the "
    "language model that produces the agent's replies. Neither publishes a way for us "
    "to delete a single person's data, and for one of them no retention period has been "
    "obtained in writing at all. They are named here because a list of what an erasure "
    "could not reach that omits a processor holding the conversation would be "
    "misleading by omission.",
    "The telephone carrier that connects the call is a fourth processor this request "
    "does not reach: it handles the caller's number, the number dialled, its own record "
    "of the call, and the sound of the call in both directions for its whole length. "
    "Calevate holds no account with that carrier — it is the voice platform's, or the "
    "business's own phone company for a number the business brought — so Calevate has no "
    "way to delete what it keeps. Removing it is a written request to whoever holds that "
    "account, and this certificate does not record one as made: until the carrier "
    "confirms a deletion in writing, a copy exists.",
    "This request record holds the number only until the erasure runs — the queued "
    "worker has to be able to find the subject — and it is cleared in the same write "
    "that records the proof. What remains afterwards is a one-way reference, which "
    "confirms an erasure to someone who already has the number and discloses nothing "
    "to anyone who does not.",
    "If this number is on a do-not-call list — the client's own or the national one — "
    "that entry is retained. Removing it would make the person callable again, which is "
    "the opposite of what suppression is for. A DNC entry records a number and a scope, "
    "and nothing else about the person.",
    "The knowledge base is SEARCHED by this request but never changed. The knowledge "
    "sources a client uploads for their agents — FAQs, price lists, staff and contact "
    "details — are content they wrote rather than a record of a caller, so this request "
    "reads them for the number and reports how many documents mention it, and stops "
    "there: removing a line from a live price list would change what the agent says on "
    "the next call, and where an agent runs on a third-party voice platform, that "
    "platform holds its own copy of the same source. So if the count below is not zero, "
    "removing this person from that content is a manual step on every copy. Superseded "
    "versions of the documents themselves are no longer "
    "kept for ever — every version this client has replaced or had rejected is deleted "
    "once it passes their knowledge-base retention period — but the version currently "
    "live is kept for as long as it is live. One copy outlives even that, and it is "
    "named here rather than left to be discovered: until 13 October 2026 each publish "
    "also froze the approved text into a sealed knowledge pack. A pack is never edited, "
    "and no erasure and no retention period deletes one — so a pack frozen before a "
    "manual removal still contains the sentence it was removed from, and a request to "
    "erase it is a request Calevate has to carry out by hand.",
    "Backups: this erasure runs against the live systems, and a backup taken BEFORE it "
    f"still contains the erased records until that backup ages out — up to "
    f"{BACKUP_WINDOW_DAYS} days. Backups are never searched or edited to remove one "
    "person: a backup that has been rewritten is no longer a backup, and the ability to "
    "restore is itself a protection this data depends on. Nothing reads a backup in "
    "normal operation. If one is ever restored, the erasure is re-applied to the "
    "restored copy as part of the restore.",
)

# The same register, structured, and the half that rides the CERTIFICATE. Prose is what
# a person reads; these are what a regulator can tabulate and what a machine can check.
# Index-aligned with `ERASURE_LIMITATIONS` — see `ErasureLimitation.keyword`.
ERASURE_EXCEPTIONS: tuple[ErasureLimitation, ...] = (
    ErasureLimitation(
        what="Audio recordings still inside their mandatory retention period.",
        keyword="recording",
        outcome=FLOOR_OUTCOME,
        why=(
            "The link this system held to every recording was cleared, so nothing in "
            "Calevate can play, download or export any of them. The audio files were "
            "destroyed as well — except those less than "
            f"{RECORDING_FLOOR_DAYS} days old, which Calevate keeps for that long under "
            "its own platform retention floor. Those are not destroyed early. They are "
            "also not kept: "
            "each one has a destruction date fixed at the moment this request ran, and "
            "the audio is deleted automatically on that date without a second request."
        ),
        # SECURITY-COMPLIANCE §4 is where the floor and the doubt about its authority
        # are written down for us; the sentence below says both things without citing it,
        # because the reader has no copy of that document.
        authority=(
            f"Calevate's own {RECORDING_FLOOR_DAYS}-day recording-retention floor, "
            "published in section 8 of the data-processing agreement — a conservative "
            "policy we set ourselves, NOT a statutory requirement: the statute said to "
            "impose it has not been identified, and whether one exists is a question "
            "with our counsel — read against the erasure duty in DPDP §12(3), which "
            "requires erasure 'unless retention of the same is necessary for the "
            "specified purpose or for compliance with any law for the time being in "
            "force'. A retention obligation therefore DEFERS an erasure rather than "
            "cancelling it, and DPDP §8(7)'s storage limitation makes keeping the data "
            "beyond that obligation a breach in itself — which is why the deferral is a "
            "scheduled destruction and not an exemption. Calevate has decided that a "
            "request does not destroy an under-age recording early: the pointer is "
            "cleared at every age, and no under-age audio is destroyed early, by us or, "
            "while we do not yet hold our own copy, at the voice platform."
        ),
    ),
    ErasureLimitation(
        what="The consent record for these calls.",
        keyword="consent",
        outcome="retained_as_evidence",
        why=(
            "The consent ledger is the append-only proof that these calls were "
            "permitted. It records the caller's number, so an erasure leaves that "
            "number on the ledger; deleting the entries would destroy the evidence that "
            "the contact was lawful rather than reduce what is known about the person."
        ),
        # Hard rule 4 (append-only ledgers), SECURITY-COMPLIANCE §4.
        authority=(
            "Calevate's consent ledger is append-only by design: an entry can be added "
            "but never edited or deleted, which is the property that lets it prove a "
            "call was permitted."
        ),
    ),
    ErasureLimitation(
        what="The billing records for these calls.",
        keyword="billing records",
        outcome="retained_as_record",
        why=(
            "The billing records are an append-only ledger. They count minutes and "
            "money and name no person, and deleting them would silently rewrite a "
            "billing period that has already been invoiced."
        ),
        # Hard rule 4 (append-only ledgers), hard rule 7 (money).
        authority=(
            "Calevate's billing ledger is append-only by design and money is never "
            "restated in place: a correction is a new entry, never a deletion."
        ),
    ),
    ErasureLimitation(
        what="Records that name this person only by name, never by number.",
        keyword="by name",
        # A DISTINCT outcome from the assistant entry's `not_reachable_by_number` below,
        # although the two describe the same limit at different scopes.
        # `deletion_proof._register` attaches counts and sentences to entries BY OUTCOME
        # precisely so reordering cannot mis-attach one, and two entries sharing a value
        # would hand the same count to both the day either acquires one.
        outcome="not_reachable_without_the_number",
        why=(
            "This erasure is keyed on the number: it is how the request identifies the "
            "person, and every place it searches free text matches the digits of that "
            "number. A sentence that named them by name instead has no number in it to "
            "match, so it is not reached. The exposure is narrow by construction — "
            "identifiers are stripped from free text before it is stored, so what can "
            "remain is a name in a sentence with no number, email or ID beside it — and "
            "it is bounded in time: those records expire on their own retention clock and "
            "are all destroyed if this business closes its account."
        ),
        # `tests/dpdp_known_gaps_test.py` holds the OPEN gap and the probe that turns CI
        # red the day the keying stops being digits; the entry below (keyword `assistant`)
        # is the same limit told for the one surface a client asks about by name. Both stay:
        # this one states the RULE, that one answers "what about the assistant?".
        authority=(
            "Calevate's erasure identifies a data principal by the telephone number the "
            "request is made for. Searching free text for a name instead would be less "
            "protective, not more: a name is not unique, so a match would destroy the "
            "records of everyone who shares it. Widening this needs a way to establish "
            "that a named record really is this person's, which is a decision taken with "
            "our clients and our counsel rather than a setting."
        ),
    ),
    ErasureLimitation(
        what="Calls that arrived with no caller number on them at all.",
        keyword="no caller number",
        outcome=UNIDENTIFIED_OUTCOME,
        why=(
            "A caller can withhold their number, and a telephone network does not always "
            "pass one this system can read. Such a call is recorded and transcribed like "
            "any other, so what is held is a real person's words and the sound of their "
            "voice with no number beside them — and this request has only a number to "
            "match on, so it cannot reach them and cannot tell whether any of them were "
            "yours. The count below is how many the business holds, not how many were "
            "this person's: knowing which were theirs is exactly what is missing. "
            "Identifying one is manual — recognising the caller from the recording and "
            "supplying the number — after which a fresh request erases that call "
            "normally. Nothing here is kept indefinitely: these calls run out their "
            "retention period like every other call and are destroyed outright when the "
            "account closes."
        ),
        # Whether the number was withheld or merely not passed is not recorded, so this
        # cannot be narrowed. `tests/erasure_subjectless_call_test.py` holds the gap.
        authority=(
            "Calevate's erasure identifies a data principal by the telephone number the "
            "request is made for, and a call that carries no number carries nothing for "
            "it to identify. Deleting unattributable calls on receipt of somebody's "
            "request would destroy other callers' records on a guess; keeping them "
            "unreported would state a completeness this request does not have. So they "
            "are counted and declared, and whether a call nobody can be matched to "
            "should be retained at all is a question for this business and its own "
            "retention policy."
        ),
    ),
    ErasureLimitation(
        what=(
            "What a person at this business typed to Calevate's assistant, where they "
            "named the caller by name rather than by number."
        ),
        keyword="assistant",
        outcome="not_reachable_by_number",
        why=(
            "Calevate's assistant keeps what was typed to it with phone numbers already "
            "replaced by placeholders, so this erasure — which finds records BY the "
            "number — removes every place the number appears. It cannot find a sentence "
            "that named the person instead, because no number appears in it to match. "
            "None of it is used to contact anyone, and it is deleted on its own schedule "
            "whether or not an erasure is asked for."
        ),
        # D-484 recorded this same limit for the assistant's distilled notes; D-540 kept
        # the raw conversation as well, so ONE entry covers both rather than two entries
        # describing the same gap in a document a data principal reads.
        authority=(
            "Calevate redacts phone numbers before anything reaches the assistant, so "
            "the number is not stored there to be found; what remains is ordinary text "
            "somebody wrote, and it expires on the same clock as the calls it discusses."
        ),
    ),
    ErasureLimitation(
        what="The call rows themselves.",
        keyword="call rows",
        outcome="retained_stripped",
        why=(
            "Each call survives as a row with its personal fields emptied — both "
            "numbers, the summary and the link to the audio are gone — rather than "
            "being deleted outright, so the minutes that were billed stay countable. "
            "What is left is a duration, a timestamp and identifiers that point at no "
            "person."
        ),
        # SECURITY-COMPLIANCE §4.
        authority=(
            "Calevate's erasure policy: erasure removes the personal data, not the fact "
            "that a call happened and was billed."
        ),
    ),
    ErasureLimitation(
        what="Anything kept by the voice platform that runs these calls.",
        keyword="voice platform",
        outcome=ENGINE_OUTCOME,
        why=(
            "The conversation itself runs on a third-party voice platform. Calevate's own "
            "record of each call — the call itself, the transcript and the outcome — is in "
            "Calevate's database and was erased by this request. The voice platform keeps "
            "its own copy of each call, and this request asks it to delete that copy call "
            "by call: the recording, the transcript, the summary and the details collected "
            "on the call. The platform keeps only the fact of the call, its length and its "
            "cost. In a workspace of the business's own on that platform the person's "
            "contact entry is erased too; in a workspace shared with other businesses it is "
            "not, because erasing it there would remove the person's history with every "
            "business sharing it. The deletion is asked once this request completes, "
            "except where Calevate does not yet hold its own copy of a connected call's "
            f"recording that is still inside the {RECORDING_FLOOR_DAYS}-day floor: that "
            "call's copy, and the contact entry, are asked deleted once Calevate holds its "
            "copy or the floor has passed, so no recording the floor keeps is destroyed at "
            "the platform before Calevate holds it. The platform may take a few nights to "
            "remove a recording it was still writing. Do not tell the data principal that "
            "copy is gone until the task for this request says the platform confirmed it."
        ),
        # `apps/web/src/lib/legal/subprocessors.ts` is the client-facing copy this entry
        # must agree with. Per-call deletion: snapshots/2026-10-15/pages/api-reference/
        # post-call/delete-call-content.md:443-533; the contact delete is workspace-wide
        # (D-691).
        authority=(
            "DPDP §8(7) storage limitation and §12(3) erasure, read against the voice "
            "platform's published API documentation: it deletes one call's content on "
            "request and confirms each deletion, and its deletion of a person applies to a "
            "whole workspace. A deletion term in our contract with that platform is still "
            "being sought; until it is signed, the platform's documentation is the only "
            "commitment behind it."
        ),
    ),
    ErasureLimitation(
        what="Copies held by the speech and language processors.",
        keyword="processors",
        outcome=PROCESSOR_OUTCOME,
        why=(
            "Two more services handle what is said on a call: the speech service that "
            "turns the audio into text and reads the transcript back for the first "
            "post-call extraction, and the language model that produces the agent's "
            "replies. Both therefore hold conversation content, and this request reaches "
            "neither. Neither publishes a way for us to delete one person's data. For "
            "the speech service no retention period has been obtained in writing at all, "
            "so the honest statement is that we do not know how long its copy lasts; for "
            "the language model the copy is a short-lived abuse-monitoring record that "
            "is best removed by never creating it, which is an approval to be applied "
            "for rather than a deletion to be requested."
        ),
        # `docs/evidence/subprocessor-erasure-reach.md` §3 is the reading;
        # `docs/LEGAL-SURFACE.md` DP-11 is the missing term; OPERATIONS §2 gate 36 closes
        # it. The sentence below states all three without naming a document the reader
        # cannot open.
        authority=(
            "DPDP §8(7) storage limitation and §12(3) erasure, read against what we have "
            "actually been able to establish about these two vendors: the speech "
            "vendor's retention period is unknown to us, and the language vendor's is "
            "reported rather than confirmed — neither vendor's documentation could be "
            "retrieved from the environment this system runs in, and neither has yet "
            "signed a data-processing term with us. This entry states the gap rather "
            "than closing it; closing it means getting those terms signed."
        ),
    ),
    ErasureLimitation(
        what="Copies held by the telephone carrier that connected these calls.",
        keyword="telephone carrier",
        outcome=TELEPHONY_OUTCOME,
        why=(
            "A telephone call reaches the voice platform over a carrier, and the carrier "
            "is not a wire: it handles the caller's number, the number dialled, its own "
            "record of the call, and the sound of the call in both directions for its "
            "whole length. Calevate holds no account with that carrier — it is the voice "
            "platform's, or the business's own phone company for a number the business "
            "brought — so Calevate has no way to delete what it keeps. Removing it takes "
            "a written request to whoever holds that account, and this certificate does "
            "not record one as made: until the carrier confirms a deletion in writing, "
            "the honest statement is that this copy exists."
        ),
        authority=(
            "DPDP §8(7) storage limitation and §12(3) erasure: the carrier is contracted "
            "by the voice platform or by the business, not by Calevate, so the deletion "
            "has to be asked of whoever holds that contract."
        ),
    ),
    ErasureLimitation(
        what="This erasure request record.",
        keyword="one-way reference",
        outcome="retained_hashed",
        why=(
            "The request held the number only for as long as the erasure took, and it "
            "was cleared in the same write that produced this certificate. What remains "
            "is a one-way reference that confirms this erasure to someone who already "
            "knows the number and discloses nothing to anyone who does not."
        ),
        # Hard rule 6 (no personal data in logs or trails); migration f4a8e1c07b62.
        authority=(
            "Calevate's rule that no personal data is kept in a log or an audit trail: "
            "the number is replaced by a one-way reference in the same write that "
            "completes the erasure."
        ),
    ),
    ErasureLimitation(
        what="Any do-not-call suppression recorded for this number.",
        keyword="do-not-call",
        outcome="retained_as_suppression",
        why=(
            "If the number is on a do-not-call list — the client's own or the national "
            "one — that entry stays. Removing it would make the person callable again, "
            "which is the opposite of what suppression is for. The entry records a "
            "number and a scope, and nothing else about the person."
        ),
        # Hard rule 5 (DNC additions propagate before the next dispatch tick).
        authority=(
            "Calevate's rule that a do-not-call entry takes effect before the next call "
            "is dispatched. Deleting the entry would put the number back in reach, which "
            "is why an erasure does not touch it."
        ),
    ),
    ErasureLimitation(
        what="The knowledge base this client's agents answer from.",
        keyword="knowledge base",
        outcome=KB_OUTCOME,
        why=(
            "A knowledge base is content the client uploaded for their agents to quote — "
            "FAQs, price lists, staff and contact details — rather than a record of a "
            "caller. This request SEARCHES it for the number and reports what it found; "
            "it does not change it. Editing a live knowledge document would change what "
            "the agent says on the next call, and where an agent runs on a third-party "
            "voice platform, that platform holds its own copy of the same source, so a "
            "removal has to be made on every copy by a person who can see what the "
            "sentence is for. Versions the client has replaced or had "
            "rejected are no longer kept indefinitely: they are deleted once they pass "
            "this account's knowledge-base retention period. The live version is kept "
            "while it is live. A THIRD COPY IS NAMED BECAUSE THAT CLOCK DOES NOT REACH "
            "IT: until 13 October 2026 publishing also froze the approved text into a "
            "sealed, content-addressed knowledge pack. Packs are never rewritten and "
            "nothing deletes one, so a pack frozen before a removal still holds the "
            "sentence, and taking it out of the packs is a separate manual act on "
            "Calevate's side."
        ),
        # SECURITY-COMPLIANCE §4 is the scope; D-179 closed our two halves;
        # DATA-MODEL §9 carries the `kb` retention category.
        authority=(
            "Calevate's erasure scope is calls, transcript turns, extracted fields, "
            "leads and recordings — knowledge-base content is not a record of a caller "
            "and is not in it. The two halves of that gap that were ours are closed: "
            "superseded and rejected knowledge versions now expire under this account's "
            "knowledge-base retention period, and this request searches the rest. What "
            "is left is a judgement about the client's own words, which is theirs to "
            "make."
        ),
    ),
    ErasureLimitation(
        what="Backup copies taken before this erasure ran.",
        keyword="backup",
        outcome=BACKUP_OUTCOME,
        why=(
            "This erasure runs against the live systems. A backup taken before it still "
            "holds the erased records until that backup ages out, which takes up to "
            f"{BACKUP_WINDOW_DAYS} days. Backups are deliberately never searched or "
            "edited to remove one person: a backup that has been rewritten can no "
            "longer be trusted to restore anything, and being able to restore is itself "
            "a protection this data depends on. Nothing reads a backup in normal "
            "operation, and if one is ever restored the erasure is re-applied to the "
            "restored copy as part of the restore."
        ),
        authority=(
            "DPDP §8(7)'s storage limitation read against §8(5)'s duty to keep "
            "reasonable security safeguards: a backup window is a safeguard, and the "
            "erasure is completed rather than cancelled by it — which is why the window "
            "is bounded and stated rather than open-ended. The number is Calevate's "
            "own backup-retention window — both copies of the backup are pruned on the "
            "same clock — and we keep it as short as restoring safely allows, for the "
            "reason it is written down with: every extra day of retention is an extra "
            "day in which an erasure request cannot fully reach our data."
        ),
    ),
)


@dataclass(frozen=True, slots=True)
class DeletionRequestRecord:
    """One erasure request, in the form that may leave the building.

    Carries `subject_ref` and never `phone_e164`: an OPEN row keeps the number so the
    worker can locate the subject, but a status page is read by more people than the
    request was filed by, and the audit trail must not become an index of who exercised
    a right (hard rule 6). Once the erasure has run the row has no number left to leak
    (migration f4a8e1c07b62) and `subject_ref` is the only handle there is — which is why
    it is READ from the row rather than re-derived from a column that is by then NULL.
    """

    id: UUID
    subject_ref: str
    status: str
    requested_at: datetime
    completed_at: datetime | None
    proof: dict[str, Any] | None
    # True when this request already existed and was returned instead of a new one.
    already_open: bool = False


@dataclass(frozen=True, slots=True)
class DeletionRequestSummary:
    """One erasure request as it appears in a LIST, which is a different disclosure from
    one request read by someone who already holds its id.

    Deliberately NOT `DeletionRequestRecord` with `proof=None`: on that record `None`
    means "no certificate was written", and a list that says so about every row would be
    telling a client their completed erasures produced no proof. `has_certificate` is the
    honest form of the same fact and costs a `proof IS NOT NULL` rather than shipping
    every certificate on the account to render an index.
    """

    id: UUID
    subject_ref: str
    status: str
    requested_at: datetime
    completed_at: datetime | None
    has_certificate: bool


# A list nobody paginates is a list that silently truncates, so the ceiling is stated
# and the caller can tell "this is all of them" from "this is the first page": the API
# returns at most this many and the screen compares the count it got against the limit it
# asked for. An offset is deliberately not offered yet — an account with more than 500
# open erasure obligations has a problem no pagination control solves.
MAX_LIST: Final = 500


def _record(row: Any, *, already_open: bool) -> DeletionRequestRecord:
    """Build the record from `id, requested_at, completed_at, proof, subject_ref`."""
    completed_at = row[2]
    return DeletionRequestRecord(
        id=row[0],
        subject_ref=str(row[4]),
        status=STATUS_PENDING if completed_at is None else STATUS_COMPLETED,
        requested_at=row[1],
        completed_at=completed_at,
        proof=row[3],
        already_open=already_open,
    )


async def _lock_subject(session: AsyncSession, *, tenant_id: UUID, phone_e164: str) -> None:
    """Serialize every erasure decision for this subject for the rest of the transaction.

    Taken BEFORE the "is one already open?" read, not after: a dedupe check outside the
    lock is the same check-then-write hole the credit ledger documents — two concurrent
    requests both see "none open" and both insert. Keyed on the hash rather than the
    number so the lock key is not another place the number appears.
    """
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"deletion:{tenant_id}:{subject_ref(phone_e164)}"},
    )


#: How long an open request may wait before its job is queued again. The job runs in one
#: transaction and has no `arq.Retry`, so a run that raises (a database error, a vendor
#: call, `job_timeout`) is finished by arq on its first attempt and the request stays open
#: with nothing left to run it; a re-filing dedupes onto that request. An hour is far
#: longer than a run can last (`WorkerSettings.job_timeout`, 300 s), and the job locks its
#: request row first, so a re-drive that meets a late original runs once and finds the
#: request completed. The same rule as `tenant_erasure.TENANT_ERASURE_REDRIVE_AFTER`.
DELETION_REDRIVE_AFTER: Final = timedelta(hours=1)

#: Open requests past `DELETION_REDRIVE_AFTER`, for the hourly overdue walk; bounded so one
#: tenant with a backlog cannot spend the walk's time budget.
_STALLED_SQL: Final = (
    "SELECT id, requested_at FROM deletion_requests "
    "WHERE completed_at IS NULL AND requested_at < :cutoff "
    "ORDER BY requested_at ASC, id ASC LIMIT 50"
)


async def redrive_stalled_erasure(
    session: AsyncSession, *, tenant_id: UUID, request_id: UUID, requested_at: datetime
) -> bool:
    """Queue `execute_deletion_request` again for an open request older than
    `DELETION_REDRIVE_AFTER`. At most once per window: the dedupe key names it. True when
    a job was queued."""
    age = datetime.now(UTC) - requested_at
    if age < DELETION_REDRIVE_AFTER:
        return False
    window = int(age / DELETION_REDRIVE_AFTER)
    queued = await enqueue_outbox_once(
        session,
        job=DELETION_JOB,
        payload={"tenant_id": str(tenant_id), "request_id": str(request_id)},
        dedupe_key=f"deletion_redrive:{request_id}:{window}",
    )
    if queued is None:
        return False
    log.warning(
        "deletion_request_redriven",
        extra={"tenant_id": str(tenant_id), "request_id": str(request_id)},
    )
    return True


async def redrive_stalled_erasures(session: AsyncSession, *, tenant_id: UUID) -> int:
    """Re-drive every stalled request of this tenant (the caller's RLS-scoped session).
    Returns how many jobs were queued."""
    rows = (
        await session.execute(
            text(_STALLED_SQL), {"cutoff": datetime.now(UTC) - DELETION_REDRIVE_AFTER}
        )
    ).all()
    queued = 0
    for request_id, requested_at in rows:
        queued += await redrive_stalled_erasure(
            session, tenant_id=tenant_id, request_id=request_id, requested_at=requested_at
        )
    return queued


#: The refusal of a data-subject erasure for one of the account's own lines.
OWN_LINE_CODE: Final = "erasure_of_own_business_number"


async def own_business_numbers(session: AsyncSession) -> frozenset[str]:
    """The account's own lines (RLS-scoped): the numbers it publishes and forwards to its
    agent, and the numbers it holds with us. None of them is a caller's number."""
    held = (
        await session.execute(text("SELECT e164 FROM phone_numbers WHERE released_at IS NULL"))
    ).all()
    return await published_numbers(session) | frozenset(str(row[0]) for row in held)


async def refuse_own_business_number(
    session: AsyncSession, *, principal: Principal, phone_e164: str, ip: str | None, via: str
) -> None:
    """Refuse a data-subject erasure whose number is one of the account's own lines.

    Every intake calls this before filing anything. A forward that showed the business's
    number (D-746) names its caller only through the lead, and the erasure never matches
    that call by the number it showed, so an erasure of the business's line would certify
    erasing a "person" while every forwarded caller's record stays: the caller is erased by
    their own number, and an owner who wants the account's data gone closes the account.
    A number held with us is refused too: it is the `to_e164` of every inbound call it
    answered, and the erasure matches `to_e164`, so it would reach every caller at once.

    The refusal is audited in its own transaction, because raising rolls back the caller's.
    """
    if phone_e164 not in await own_business_numbers(session):
        return
    assert principal.tenant_id is not None
    async with tenant_session(principal.tenant_id) as audited:
        await write_audit(
            audited,
            action="dpdp.deletion_refused",
            actor=principal,
            tenant_id=principal.tenant_id,
            object_type="data_subject",
            object_id=subject_ref(phone_e164),
            ip=ip,
            summary={"reason": OWN_LINE_CODE, "via": via},
        )
    raise ProblemError.business_rule(
        OWN_LINE_CODE,
        "This is your business's own number, not a caller's, so it cannot be erased as a "
        "person's data.",
        remediation=(
            "To erase a caller whose call came through this number, use the caller's own "
            "number. To remove all of your account's data, close the account."
        ),
    )


async def request_erasure(
    session: AsyncSession, *, tenant_id: UUID, phone_e164: str
) -> DeletionRequestRecord:
    """File a DPDP erasure request for one phone number and queue its execution.

    Returns the OPEN request for this subject — the one just created, or the one that was
    already in flight (`already_open=True`). Does not commit: the row, the outbox job and
    the caller's `audit_log` entry share one transaction on purpose.
    """
    await _lock_subject(session, tenant_id=tenant_id, phone_e164=phone_e164)

    existing = (
        await session.execute(
            text(
                "SELECT id, requested_at, completed_at, proof, subject_ref "
                "FROM deletion_requests "
                "WHERE phone_e164 = :phone AND completed_at IS NULL "
                "ORDER BY requested_at ASC, id ASC LIMIT 1"
            ),
            {"phone": phone_e164},
        )
    ).first()
    if existing is not None:
        # IDS ONLY, AND NO `subject_ref` (hard rule 6). This line used to carry the ref,
        # and `list_requests` below already states why it must not: the value is
        # PSEUDONYMOUS, not anonymous — Indian mobile E.164 is a ~10^9 space anyone can
        # enumerate against an unsalted digest in seconds — so a log stream carrying it is
        # a log stream carrying the number to anyone with a candidate in mind. That
        # docstring says the ref stays "behind `org:read` and out of every log line"; this
        # module was the thing contradicting it. The request id answers every operational
        # question this line exists for, and `audit_log` keeps the subject correlation
        # where it belongs — access-controlled and durable.
        log.info(
            "deletion_request_deduped",
            extra={"tenant_id": str(tenant_id), "request_id": str(existing[0])},
        )
        record = _record(existing, already_open=True)
        await redrive_stalled_erasure(
            session, tenant_id=tenant_id, request_id=record.id, requested_at=record.requested_at
        )
        return record

    request_id = uuid7()
    # `subject_ref` is written at insert time, not derived at read time: the number is
    # cleared when the erasure completes (migration f4a8e1c07b62) and the hash is what
    # remains to answer "have we already erased this person?".
    inserted = (
        await session.execute(
            text(
                "INSERT INTO deletion_requests (id, tenant_id, phone_e164, subject_ref, scope, "
                "requested_at, created_at) VALUES (:id, :tid, :phone, :ref, :scope, now(), now()) "
                "RETURNING id, requested_at, completed_at, proof, subject_ref"
            ),
            {
                "id": request_id,
                "tid": tenant_id,
                "phone": phone_e164,
                "ref": subject_ref(phone_e164),
                "scope": DELETION_SCOPE,
            },
        )
    ).first()
    assert inserted is not None  # RETURNING on a single-row INSERT

    # The other half of the same transaction. The payload is exactly the two keys
    # `execute_deletion_request` reads; the number is NOT in it — the worker resolves the
    # subject from the row it is pointed at, so a queue dump is not a list of people who
    # asked to be forgotten (hard rule 6).
    await enqueue_outbox(
        session,
        job=DELETION_JOB,
        payload={"tenant_id": str(tenant_id), "request_id": str(request_id)},
    )

    # Ids only — see the dedupe branch above for why the `subject_ref` is not here.
    log.info(
        "deletion_requested",
        extra={"tenant_id": str(tenant_id), "request_id": str(request_id)},
    )
    return _record(inserted, already_open=False)


async def refile_erasure_for_late_records(
    session: AsyncSession, *, tenant_id: UUID, call_id: UUID, phones: Iterable[str | None]
) -> UUID | None:
    """The subject's instruction outlives the certificate: re-file it for a call whose
    records arrived AFTER the erasure ran (D-310).

    THE DEFECT THIS CLOSES, measured rather than argued
    (`tests/erasure_late_arrival_test.py`). `execute_deletion_request` erases what exists
    when it runs. A call that was still IN FLIGHT when the request executed has almost
    nothing yet — the `calls` row and nothing else — so the erasure clears its numbers,
    writes the proof, and the client hands the data principal a certificate. The call
    then ends and the ordinary post-call pipeline writes the transcript verbatim, the
    extraction, the summary, the recording, the archived vendor document and a `leads`
    row carrying the very number the certificate says was erased. No replay, no poller,
    no adversary: the two are simply concurrent, and the erasure had no way to reach
    forward. Everything the certificate asserts becomes false within the pipeline's
    two-minute SLO, and nothing anywhere reports it.

    THE BOUNDARY IS THE CALL'S OWN START, and it is the whole rule. A completed erasure
    covers a call that had already STARTED when the erasure executed, whenever that
    call's records land. It does NOT cover a call the same person places next month:
    `request_erasure`'s own docstring says erasure is not a terminal state for a phone
    number, and treating it as one would silently destroy records the person's later
    call lawfully created. Expressed as `completed_at >= COALESCE(started_at,
    created_at)` in one statement over two RLS-scoped tables, so no clock arithmetic
    happens in Python and no second definition of "covered" can drift from this one.

    WHY RE-FILE RATHER THAN ERASE IN PLACE. A second erasure of one subject is exactly
    what `deletion_requests` is: filing one reuses the whole mechanism — the worker, the
    object-store arms, the recording floor holds — instead of adding a second, thinner
    copy of the erase statements that would then have to be kept in step (CLAUDE.md: one
    way per problem). It also produces the artefact the data principal is owed: a second
    proof, stating what the late records were and when they went. Amending the first
    proof was rejected — it has already been handed on, and a certificate that changes
    after the fact is not evidence.

    Returns the request id when one was filed or was already open, else `None`. Does not
    commit: the caller's transaction owns the row and the outbox job together, which is
    the property `request_erasure` is built on.
    """
    # The call's live lead is a subject of it too, exactly as `execute_deletion_request`
    # reaches a call through `lead_id`: a forward that showed the business's own number
    # (D-746) names its caller only by the call-back number filed as the lead, and an
    # erasure of that number completing mid-call is otherwise never found again.
    lead_phone = (
        await session.execute(
            text(
                "SELECT l.phone_e164 FROM calls c JOIN leads l ON l.id = c.lead_id "
                "WHERE c.id = :cid AND l.deleted_at IS NULL"
            ),
            {"cid": call_id},
        )
    ).scalar()
    # The business's own lines are never a subject (D-1103): an erasure of one completed
    # before intake refused them must not be filed again by every call it was under way on.
    own = await own_business_numbers(session)
    candidates = sorted({phone for phone in (*phones, lead_phone) if phone and phone not in own})
    if not candidates:
        return None
    # ONE ROUND TRIP, AND THE REF COMES BACK WITH THE ROW. This used to select only
    # `d.id`, then issue a SECOND query to read `subject_ref` off that same row, then
    # search `candidates` for a phone whose ref matched — a search that could not fail,
    # because the row was selected by `d.subject_ref = ANY(:refs)` in the first place. It
    # therefore needed a no-cover suppression on its own "no match" branch (spelled out
    # here would re-trigger coverage's own exclude regex, from a COMMENT — which is a
    # trap worth naming: the directive is matched anywhere on a line, prose included).
    # A suppressed branch on a compliance surface is what the coverage ratchet counts as
    # an uncovered unit (D-29). Returning the ref with the row deletes the second query,
    # the search and the dead branch together: `by_ref` is keyed on exactly the values the
    # WHERE clause filtered on, so the lookup is total by construction rather than by a
    # comment claiming it is.
    by_ref = {subject_ref(phone): phone for phone in candidates}
    covering = (
        await session.execute(
            text(
                "SELECT d.id, d.subject_ref FROM deletion_requests d, calls c "
                "WHERE c.id = :cid AND d.subject_ref = ANY(:refs) "
                "AND d.completed_at IS NOT NULL "
                "AND d.completed_at >= COALESCE(c.started_at, c.created_at) "
                "ORDER BY d.completed_at DESC LIMIT 1"
            ),
            {"cid": call_id, "refs": list(by_ref)},
        )
    ).first()
    if covering is None:
        return None
    # WHICH of the two numbers was erased is a fact we hold, so it is read rather than
    # guessed: re-filing for the business's own line would erase the wrong subject. A
    # KeyError here would mean the database returned a row the WHERE clause excludes,
    # which is a broken invariant and must surface as one — not be caught and turned into
    # a silent `return None` that leaves the late records unerased.
    subject = by_ref[str(covering[1])]
    record = await request_erasure(session, tenant_id=tenant_id, phone_e164=subject)
    # Ids and hashes only (hard rule 6). `covered_by` is what makes this legible in an
    # incident: it names the certificate the late records made incomplete.
    log.warning(
        "deletion_refiled_for_late_records",
        extra={
            "tenant_id": str(tenant_id),
            "call_id": str(call_id),
            "covered_by": str(covering[0]),
            "request_id": str(record.id),
        },
    )
    return record.id


async def get_request(session: AsyncSession, *, request_id: UUID) -> DeletionRequestRecord:
    """The status of one request, including the proof certificate once it exists.

    RLS scopes the lookup, so another tenant's request is simply not found — which is
    also the answer a nonexistent id gets, deliberately (`ProblemError.not_found`).

    Reads `subject_ref` and never `phone_e164`: a completed request no longer holds a
    number, and a status read has no business selecting one when it does.
    """
    row = (
        await session.execute(
            text(
                "SELECT id, requested_at, completed_at, proof, subject_ref "
                "FROM deletion_requests WHERE id = :rid"
            ),
            {"rid": request_id},
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Deletion request")
    return _record(row, already_open=False)


async def list_requests(session: AsyncSession, *, limit: int = 100) -> list[DeletionRequestSummary]:
    """Every erasure request this tenant has filed, newest first.

    The gap this closes: a filed request was reachable only by its opaque id, so a client
    who closed the tab lost the handle on an in-flight legal obligation that has a
    statutory clock running on it. "Which erasures do I owe an answer on?" is a question
    the fiduciary has to be able to ask of their own account.

    **`phone_e164` is not selected.** An OPEN row still carries the number (the worker has
    to be able to find the subject), so a list is precisely where it would leak in bulk:
    one read would return every number this account has been asked to erase — a ready-made
    index of the people who exercised the right. `subject_ref` is what a list may carry,
    and the column is not even named in the query so a later edit cannot widen it by
    accident (the same construction `export.py` uses to keep raw `text` out of reach).

    `subject_ref` is pseudonymous, NOT anonymous, and the difference is worth stating
    where someone might rely on it: the Indian mobile space is small enough to enumerate,
    so a hash confirms a number to a reader who already has one in mind rather than
    hiding it from a determined one. That is exactly what it is for here — the client
    matching their own case file to a row — and it is why this stays behind `org:read`
    and out of every log line, instead of being treated as safe to publish.

    RLS scopes the query (hard rule 1): there is no `tenant_id` predicate because the
    session's transaction carries `app.tenant_id`, the same contract the rest of this
    module and `crm/service.py` document. `tests/deletion_request_test.py` proves the
    zero-rows case across tenants rather than trusting it.

    Not audited, for the same reason the single-request read is not: it discloses no
    personal data, it is the question support is asked most often, and an audit chain that
    grows a row per page view stops being readable.
    """
    rows = (
        await session.execute(
            text(
                "SELECT id, requested_at, completed_at, (proof IS NOT NULL), subject_ref "
                "FROM deletion_requests ORDER BY requested_at DESC, id DESC LIMIT :n"
            ),
            {"n": min(limit, MAX_LIST)},
        )
    ).all()
    return [
        DeletionRequestSummary(
            id=row[0],
            subject_ref=str(row[4]),
            status=STATUS_PENDING if row[2] is None else STATUS_COMPLETED,
            requested_at=row[1],
            completed_at=row[2],
            has_certificate=bool(row[3]),
        )
        for row in rows
    ]


__all__ = [
    "BACKUP_OUTCOME",
    "BACKUP_WINDOW_DAYS",
    "CALLER_MEMORY_KEY",
    "CALLER_VECTOR_KEY",
    "DELETION_JOB",
    "DELETION_REDRIVE_AFTER",
    "DELETION_SCOPE",
    "ENGINE_OUTCOME",
    "ERASURE_EXCEPTIONS",
    "ERASURE_LIMITATIONS",
    "FLOOR_COUNT_KEY",
    "FLOOR_OUTCOME",
    "KB_MATCH_KEY",
    "KB_OUTCOME",
    "MAX_LIST",
    "OWN_LINE_CODE",
    "PROCESSOR_OUTCOME",
    "RECALLED_DIALS_KEY",
    "RECORDING_FLOOR_DAYS",
    "STATUS_COMPLETED",
    "STATUS_PENDING",
    "TELEPHONY_OUTCOME",
    "UNIDENTIFIED_COUNT_KEY",
    "UNIDENTIFIED_OUTCOME",
    "DeletionRequestRecord",
    "DeletionRequestSummary",
    "ErasureLimitation",
    "get_request",
    "list_requests",
    "own_business_numbers",
    "redrive_stalled_erasure",
    "redrive_stalled_erasures",
    "refile_erasure_for_late_records",
    "refuse_own_business_number",
    "request_erasure",
]
