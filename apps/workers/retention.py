"""Retention enforcement and DPDP erasure-with-proof (SEC-COMP §4, FLOWS §9).

Two jobs that are legal obligations rather than features:

**Retention sweep** — `retention_policies` sets a TTL and an action per data category.
Without a job that reads them the table is a promise we make in the DPA and do not
keep. TRAI's 90-day recording floor is enforced twice: a DB CHECK stops anyone
configuring less, and this job refuses to act on a policy that somehow claims less.

**Erasure with proof** — a DPDP request locates a phone number across calls, turns,
leads and recordings, applies the erasure, and writes a proof JSON recording *what,
where, when and hashes*. The proof is the deliverable: "we deleted it" is a claim, a
per-row hash list is evidence.

Anonymize vs delete, and why anonymize is usually right: deleting a call row would take
its `usage_events` with it (FK RESTRICT) and silently rewrite a billing period. So the
default action neutralizes the personal data and keeps the countable shell — the
minutes still happened.

DELIVERED WEBHOOK BODIES (D-23) and RECORDINGS are the personal data this module expires
OUTSIDE Postgres, and both go through `_sweep_objects_in_batches`: select the keys, delete
the objects, and only then clear the references, so a crash leaves a reference to a
deleted object (harmless) rather than an object nothing can name (unreachable forever).

THE RECORDING BYTES USED TO SURVIVE EVERYTHING. This module cleared `calls.recording_url`
and said in a comment that the object-store lifecycle rule removed the audio. It does not
— SEC-COMP §4 records what `infra/object-lifecycle/` actually is, a bucket-wide 2555-day
growth CEILING that "CANNOT follow the retention policy" — so a tenant's 90-day recording
policy expired the POINTER and left the audio for seven years, and an erasure request made
it worse: clearing the pointer destroyed the only handle anything had on the key, so the
sweep (`WHERE recording_url IS NOT NULL`) could never reach it again. Filing a DPDP
erasure made the recording permanently undeletable. Both halves are closed: the sweep
destroys the bytes at `max(ttl, floor)`, and the erasure destroys the ones past the floor
and SCHEDULES the rest in `recording_erasure_holds` (`_erase_recordings`).

ARCHIVED RAW ENGINE PAYLOADS (D-126) are the third store outside Postgres. The archive
carries the caller's number and the transcript, so `_erase_engine_payloads` deletes it by
`{tenant}/{call}` prefix on both erasure paths. Until D-179 that erasure arm was the ONLY
thing that ever removed one: no `retention_policies.data_category` covered the archive, so
the copy belonging to everyone who never filed a §12 request was kept for ever behind a
bucket lifecycle rule nothing has ever applied (infra/README §5). It now expires on the
tenant's own `engine_payload` policy, through the same `_erase_engine_payloads` the
erasure uses — one definition of "destroy a call's archived payloads", two callers.

SUPERSEDED KNOWLEDGE-BASE VERSIONS are the fourth store, and the one that is not about
callers at all: a client's uploaded FAQs and price lists name their staff, their doctors
and their contact numbers. Publishing a new version ARCHIVES the old one
(`kb/service.publish_source`), and nothing had ever deleted a `kb_documents` row — so
every version ever published survived, including the ones no screen shows. The `kb`
category (D-179) expires those, and only those: the LIVE version is what the agent
answers from and a retention clock that deleted it would be an outage we caused.

THE UPLOADED CONTACT LIST AND THE PROMISED CALL-BACK are the two stores that had no
clock of any kind: `campaign_contacts` (a name, a number, every column the client pasted
from their CSV, and an unsalted hash of the number — for people who may never have been
dialled at all) and `scheduled_callbacks` (`phone_e164 NOT NULL` and a model-written note
about what the caller wanted). Both were reachable ONLY by a §12 erasure, which means only
for the data principals who knew to ask; the rest were kept for ever. Neither gets a
category of its own — see `DERIVED_COPIES`, which records why and what each one rides
instead: the uploaded list on the client's own CRM clock, the call-back on the clock of
the conversation it was promised in.

Vendor-side copies are the open edge, honestly marked: where a vendor offers no deletion we
can perform, `engine_deletion` is recorded as `unconfirmed` in the proof rather than
asserted, and each erasure opens `processor_erasure_tasks` rows naming the vendor ids a
written request must quote. ThinnestAI is the exception: it deletes a call's content
(D-798) and, for a tenant erasure, the account's agents, contacts and own workspace
(D-922), each by a job queued here that confirms the task. A proof that overclaims is
worse than one that says what it does not know.

THE SWEEP'S COST SHAPE (see `_due_tenants` and `sweep_tenant`): the tick costs one
probe per tenant that CAN hold call data, not one session per organization on the
platform, and each tenant may consume at most `TENANT_ROW_BUDGET` rows per category
before the rest is deferred to the next tick.

THE CLOCK (see `_call_clock`): every arm dates a call's data from when the call ended,
and `calls.ended_at` is a nullable VENDOR-supplied field. A call the engine never dated
used to match no predicate at all and kept its recording pointer, transcript and summary
forever. The clock now falls back to our own `created_at` plus the metered duration.

THE ONE THING THIS MODULE REFUSES TO DECIDE: whether to destroy a recording younger than
the retention floor EARLY, on request. SEC-COMP §4 says erasure covers recordings, §1 says
the floor is a minimum, and the doc reserves the choice for the founder while forbidding
anyone to "make the pointer-clear conditional on age". Both constraints are honoured: the
pointer is cleared at every age, and no under-floor recording is ever destroyed early.

What the deferral is NOT is a refusal. DPDP §12(3) obliges erasure "unless retention of
the same is necessary … for compliance with any law", and DPDP §8(7) makes keeping the
data past the end of that necessity a breach in itself — so a retention obligation moves
an erasure's date, it does not cancel it. `recording_erasure_holds` is that date made
durable, and the collision keeps its rate in the log stream (`_FLOOR_COLLISION_LOG`) and
its numbers in the proof (`recordings_within_trai_floor`, `recordings_destroyed`,
`recording_hold_until`).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Final
from uuid import UUID

from calevate_shared.engine import PIPECAT_REF_PREFIX
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.callbacks import on_call
from apps.api.compliance.dnc_recall import enqueue_erasure_recall
from apps.api.compliance.engine_content import (
    DELETED_PER_CALL,
    deletes_call_content,
    queue_engine_content_deletion,
)
from apps.api.compliance.engine_tenant_erasure import (
    VOICE_PLATFORM_ACCOUNT_DELETION,
    VOICE_PLATFORM_ACCOUNT_SENTENCE,
    developer_workspace_parties,
    owed_tenant_engine_erasures,
    queue_engine_tenant_erasure,
)
from apps.api.compliance.processor_erasure import (
    CONTACT_NOT_ASKED,
    MANUAL_ERASURE_ENGINES,
    MANUAL_ERASURE_SENTENCE,
    OWN_RUNTIME_ENGINES,
    VOICE_PLATFORM_CONTENT_AND_CONTACT_DELETION,
    VOICE_PLATFORM_CONTENT_AND_CONTACT_SENTENCE,
    VOICE_PLATFORM_CONTENT_DELETION,
    VOICE_PLATFORM_CONTENT_DELETION_SENTENCE,
    VOICE_PLATFORM_TENANT_CONTENT_SENTENCE,
    engine_held_call_refs,
    held_contact_erasures,
    manual_erasure_refs,
    open_tasks_for_request,
    quotable_ref,
)
from apps.api.compliance.rights_desk import answer_with_completed_erasure
from apps.api.compliance.subject_calls import SUBJECT_CALLS_SQL
from apps.api.core.alerting import alert
from apps.api.core.logging import get_logger
from apps.api.db.base import uuid7
from apps.api.db.result import rowcount_of
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.insights.service import scrub_quotes_for_calls
from apps.api.reliability.service import enqueue_outbox
from apps.api.retrieval.caller_erasure import (
    EXPIRE_CHUNKS_SQL,
    EXPIRE_MEMORIES_SQL,
    MEMORY_RETENTION_CATEGORY,
    erase_subject_vectors,
    erase_tenant_vectors,
    erasure_sentence,
    unreachable_generations,
)
from apps.api.retrieval.supermemory_index import purge_tenant_index
from apps.api.tenancy.engine_retention import call_content_days
from apps.api.tenancy.engine_workspace import own_workspace
from apps.workers import storage
from apps.workers.engine_customer_data import seal_subject
from apps.workers.fleet_walk import WalkBudget, resumed_walk

log = get_logger(__name__)

# TRAI floor (SEC-COMP §1). Duplicated from the DB CHECK on purpose: a policy row that
# somehow claims less must not cause this job to delete a recording early.
RECORDING_FLOOR_DAYS = 90
ANONYMIZED_PHONE = "+910000000000"
REDACTED_MARK = "[erased]"

# THE ERASURE / FLOOR COLLISION — WHAT THIS MODULE MAY AND MAY NOT DO ABOUT IT.
#
# SEC-COMP §4 describes erasure as covering recordings; SEC-COMP §1 records the TRAI
# 90-day retention floor. For a recording younger than 90 days those point opposite
# ways. The doc says in terms that the decision is the founder's, that it needs the
# Bolna erasure commitment (pilot gate 12(f)) in hand, and that until then nobody may
# "make the pointer-clear conditional on age". So this module does NOT resolve it and
# does not gate on age: the pointer is cleared at any age, exactly as before, and
# `compliance.deletion.ERASURE_LIMITATIONS` is what tells the data principal.
#
# What it does do is stop the collision being SILENT. Counting the recordings this
# erasure reached inside the floor turns "the two sections disagree" into a number a
# human can act on — how often it actually happens, on which requests — which is the
# first thing whoever resolves this will ask for.
_FLOOR_COLLISION_LOG = "erasure_within_recording_floor"

# ...and WHERE the count is written. It used to ride only the job's return string and a
# WARNING, which put it in the log stream and nowhere durable: the certificate a client
# detaches and hands to a data principal had to say "this certificate does not state how
# many", because after the pointer clear the question is unanswerable — `recording_url`
# is NULL on every row the request touched and no later reader can reconstruct which of
# them were young. So the count goes in the PROOF, where it outlives the process that
# computed it.
#
# The receiving half was built first and waited for this: `ErasureScopeOut` already
# models the field as `int | None` (strict, so an unmodelled key would 500 the status
# read), and `deletion_proof._floor_sentence` already switches its wording on it. Absent
# still means "not recorded" — proofs written before this change keep certifying that
# they do not state the number, and hard rule 4 forbids back-filling them.
#
# DUPLICATED from `apps.api.compliance.deletion.FLOOR_COUNT_KEY` rather than imported,
# for the same reason `RECORDING_FLOOR_DAYS` is duplicated in both directions: a worker
# has no business importing the API's compliance package — with its outbox producer and
# its session dependencies — in order to name a JSON key. `tests/erasure_floor_count_test`
# pins the two spellings together so they cannot drift.
FLOOR_COUNT_KEY = "recordings_within_trai_floor"

# The other two facts the proof now records about the audio, spelled the same in both
# packages for the same reason (`tests/recording_erasure_test` pins them together).
#
# `recordings_destroyed` is the count this erasure actually put beyond recovery, and
# `recording_hold_until` is the ISO instant the last DEFERRED one is destroyed on. Both
# are absent from every proof written before the bytes were reachable at all, and absent
# still means "not recorded" rather than zero — the certificate says so in words.
DESTROYED_COUNT_KEY = "recordings_destroyed"
HOLD_UNTIL_KEY = "recording_hold_until"

# How many knowledge-base documents mention the subject's number (D-179). Spelled the
# same in `apps.api.compliance.deletion.KB_MATCH_KEY` and duplicated rather than imported,
# for the reason the three keys above are: a worker has no business importing the API's
# compliance package to name a JSON key. `tests/kb_retention_test.py` pins the spellings.
#
# ABSENT IS NOT ZERO here as well, and it matters more than on the counts above: every
# proof written before this search existed carries no key, and a rendered `0` would tell a
# data principal "we looked and found nothing" about an erasure that never looked. The
# certificate says the three states in three different sentences.
KB_MATCH_KEY = "knowledge_base_documents_matched"

# How many of this account's call records no erasure can reach, because the other party
# was never recorded on them. Spelled the same in
# `apps.api.compliance.deletion.UNIDENTIFIED_COUNT_KEY` and duplicated for the reason the
# key above is; `tests/erasure_subjectless_call_test.py` pins the spellings.
#
# ABSENT IS NOT ZERO, as everywhere else on this proof: a rendered 0 on a proof written
# before anything counted would tell a data principal the account holds no such calls.
UNIDENTIFIED_COUNT_KEY = "calls_without_an_identifiable_party"

# How many SEARCHABLE PROJECTIONS of this person's words this erasure destroyed, and how
# many remembered facts about them went with them (D-503). Spelled the same in
# `apps.api.compliance.deletion` and duplicated rather than imported, for the reason the
# four keys above are: a worker has no business importing the API's compliance package to
# name a JSON key. `tests/caller_chunks_erasure_test.py` pins the spellings.
#
# ABSENT IS NOT ZERO, as everywhere else on this document: every proof written before
# `caller_chunks` existed carries no key, and a rendered `0` would tell a data principal
# "we looked in the vector store and there was nothing" about an erasure that could not
# look. The certificate says the two states in two different sentences.
CALLER_VECTOR_KEY = "caller_vectors_erased"
CALLER_MEMORY_KEY = "caller_memories_erased"

# How many booked, not yet connected dials to this person the recall job is asked to call
# off (D-807, D-810). `apps.api.compliance.deletion.RECALLED_DIALS_KEY`, duplicated for the
# reason the keys above are; `tests/erasure_certificate_test.py` pins the spellings.
RECALLED_DIALS_KEY = "booked_dials_recall_requested"

# Rows touched by ONE statement. Small enough that the sweep never holds a lock long
# enough to matter to a live call writing to the same tables.
SWEEP_BATCH_ROWS = 1_000
# Rows one tenant may consume PER CATEGORY per tick. The bound is what stops a single
# enormous tenant (a churned client with two years of calls, whose countdown starts at
# offboarding — FLOWS §9) from owning the whole tick while everyone else's TTLs slide.
# What is left over is not lost: it is `deferred`, and the next tick starts with the
# oldest rows again because every batch is ordered oldest-first.
TENANT_ROW_BUDGET = 20_000

# Rows ONE erasure statement may remove. Same order of magnitude as `TENANT_ERASURE_BATCH`
# and for the same reason — keep each statement's row count bounded — but note what is
# deliberately NOT here: there is no row BUDGET beside it. See `_delete_in_batches`.
SUBJECT_ERASURE_BATCH = 500
# The loop's stop, and it RAISES rather than returning what it has. At 500 rows a batch
# this is five million rows on one predicate, which is not a tenant this product has; a
# run that reaches it is a predicate that is not making progress, and the honest answer
# to that is a rolled-back transaction and no certificate. Silently returning a partial
# count would put "we erased everything" on a document that is false.
_MAX_ERASURE_BATCHES = 10_000

# WHICH DERIVED COPY BELONGS TO WHICH CATEGORY — the policy, expressed in the same
# vocabulary the DPA uses (`data_category` + a `retention_policies` row), never as a
# hardcoded "and also delete X" bolted onto a sweep.
#
# The problem this answers: `calls.summary` and `call_extractions.data` are both
# written FROM the transcript. Ageing the transcript out and leaving them behind makes
# "transcripts are retained for N days" true of a table and false of a person — the
# summary is model-written prose about what the caller said, and the extraction payload
# is their name, their callback number and every field the schema captured.
#
# The split below classifies each derived copy by WHAT IT IS, and then lets the tenant's
# own policy row decide when it goes:
#
#   transcript → calls.summary          a retelling of the conversation. Same personal
#                                       data as the turns it paraphrases, so it lives
#                                       and dies on the transcript clock.
#   lead       → call_extractions.data  structured CRM fields — the same class of thing
#                                       as `leads.data`, which is what the client bought
#                                       and keeps using after the raw transcript is
#                                       gone. So it expires on the LEAD clock (default
#                                       1095d), not the transcript clock (365d), and
#                                       not never.
#
# Conservative on both sides: nothing personal outlives its category, and no CRM field
# is deleted earlier than the CRM category the client already agreed to. See the
# module tests for the same statement in a compliance reviewer's words.
#   lead       → webhook_deliveries  the CRM payload we POSTed to the client's own
#                .payload_ref         endpoint (D-23) — the same fields as
#                                     `call_extractions.data`, kept as an object so
#                                     support can answer "what did you send us?". Same
#                                     class of data, so the same clock; expiring it on
#                                     any other would mean "leads are kept for N days"
#                                     is true of a table and false of a bucket.
DERIVED_COPIES: Mapping[str, tuple[str, ...]] = {
    "transcript": (
        # The English summary, the one in the call's language, the headline, the next step and
        # the engine's insights (the customer's objections in their words) are all prose about
        # the conversation, and `transcript_turns.text_en` is the conversation itself in
        # English: the transcript's clock, every one.
        "calls.summary+summary_local+headline+next_step+goal_reason+insights",
        "transcript_turns.text_en",
        # The gap quotes are transcript text by another name: the detector copies the
        # caller's question and the agent's deflection out of `transcript_turns.
        # text_redacted`. They belong to the transcript's clock, not to a clock of their
        # own — a category nobody sets is a category that never expires.
        "knowledge_gap_occurrences.question_redacted",
        "knowledge_gaps.example_question_redacted",
        # THE VECTOR AND THE LEXEMES (D-503). `caller_chunks` stores no content, and it is
        # still a copy of the transcript: an embedding is derived from the text by a
        # deterministic function of it and is substantially invertible, and `tsv` is
        # literally the caller's words as lexemes. A projection that outlived the turns it
        # projects would make "transcripts are kept for N days" true of a table and false of
        # a person — the sentence this whole mapping exists to keep true.
        "caller_chunks.tsv+embedding (transcript scopes)",
        # THE HANDOVER BRIEF, which is the same class of thing one entry up and was in no
        # clock at all. `workers/handoff.py::_record` writes a model-written `reason` (why
        # the caller asked for a person) and `summary` (what had been said so far) against
        # the call they were spoken on. Redacted on write — and redacted is not erased,
        # exactly as the gap quotes above had to learn: redaction removes identifiers from
        # a sentence and leaves the sentence, which is the caller's own account of their
        # problem. A table no category names never expires, so before this these two
        # columns outlived the transcript they paraphrase.
        "handoff_attempts.reason+summary",
        # THE PROMISED CALL-BACK, which was in no clock at all until this entry and is the
        # nearest twin of the brief one line up: `scheduled_callbacks.note` is a model's
        # written account of what a caller asked for, and `phone_e164` is how we would ring
        # them about it. Both are derived from one conversation, so they expire with the
        # words of that conversation.
        #
        # THE REJECTED ALTERNATIVE WAS THE `lead` CLOCK (1095 days), which is where the
        # other table this change reaches — `campaign_contacts` — landed. A call-back is
        # not a thing the client bought and keeps using: it is one sentence about one call,
        # and putting it on the CRM clock would keep a model's paraphrase of a phone call
        # three times longer than the transcript it paraphrases. That is the exact shape
        # `DERIVED_COPIES` exists to refuse.
        "scheduled_callbacks.phone_e164+note",
    ),
    # D-507. `caller_memories.fact` AND the caller-memory chunks used to sit in the
    # `transcript` tuple above, on the argument that a memory is distilled from what the
    # caller said and so belongs to the clock of the words it came from — and that a new
    # category would be "a number the founder has to give and a row every existing tenant
    # needs". The founder gave the number (180 days, `delete`) and the migration writes the
    # row, so what is left of that argument is the half that was always weakest: the
    # PURPOSE of a memory is to outlive the call, which is exactly why inheriting the
    # call's clock was the wrong shape rather than a convenient one. A fact kept for the
    # tenant's 365-day transcript default outlived the conversation it was distilled from
    # by design.
    "caller_memory": (
        "caller_chunks.tsv+embedding (caller memory scope)",
        "caller_memories.fact",
    ),
    "lead": (
        "call_extractions.data",
        "webhook_deliveries.payload_ref",
        # The same projection under the CRM clock, because the lead scope's chunks are the
        # same class of thing as `call_extractions.data` — structured fields the client
        # bought and keeps using after the raw transcript is gone. One table, two clocks,
        # decided by the row's own `retention_category`, which the projection registry sets
        # from `models.SUBJECT_RETENTION` so a scope cannot choose its own.
        "caller_chunks.tsv+embedding (lead scope)",
        # THE UPLOADED CONTACT LIST, which had no clock at all and is the purest
        # "data principal who never chose us" store in the schema: a name, a number, every
        # column the client pasted beside them, and a dedupe hash — for people who may
        # never have been dialled. DPDP §8(7) gives no dispensation for a row that was
        # never used.
        #
        # ON THE CRM CLOCK AND NOT ON A CATEGORY OF ITS OWN, which is a decision and not a
        # shortcut. A new `campaign_contact` category would need a NUMBER, and this
        # repository has already recorded that the number is the founder's to give because
        # it is a term of the client DPA rather than an engineering default. Hard rule 11
        # forbids inventing it here. What an uploaded contact list IS, meanwhile, is
        # already decided: a name, a number and the client's own pasted fields — the same
        # class of thing as `leads.data`, which the client uploaded or captured, bought,
        # and keeps using. So it rides the period they already agreed to and we already
        # publish (1095 days, `/legal/privacy` §9), which is a period that ENDS. The
        # founder shortening it later is one seed row and one migration; leaving the rows
        # immortal until that conversation happens was the defect.
        #
        # Two consequences of riding an existing category rather than minting one, both
        # load-bearing: the caller-facing notice (`compliance/caller_notice`) renders only
        # categories it has a label for, so a new one would have been silently omitted from
        # the document callers read; and SECURITY-COMPLIANCE §1's retention table would
        # have needed a row this change cannot write.
        "campaign_contacts.phone_e164+name+custom",
        # A Follow-up run's copy of the number it calls (D-940): the lead's number, on the
        # lead's clock, from when the run started. Settled runs only; an open one ends
        # within its own `max_days` (at most `FOLLOW_UP_DAYS_CEILING`) and is taken next sweep.
        "follow_up_runs.phone_e164",
    ),
}


# THE CALL'S RETENTION CLOCK — and why it is not simply `ended_at`.
#
# Every arm of this sweep dates a call's data from when the call ENDED. `calls.ended_at`
# is nullable and VENDOR-SUPPLIED: an adapter reads it out of the execution payload when
# the vendor sends one, and the pipeline's upsert keeps NULL when the vendor never sends one
# (`ended_at = COALESCE(EXCLUDED.ended_at, calls.ended_at)`). Transcript turns, the
# recording pointer and the summary are all written regardless.
#
# `ended_at < :cutoff` is NULL for such a row, so it matches nothing — not the probe,
# not one of the four statements below. A call the engine never dated therefore kept its
# recording pointer, its transcript and its summary FOREVER, with no counter, no alert
# and no way for the tenant's own policy to reach it. That is a legal obligation a
# vendor's missing field could switch off.
#
# The fallback is our own `created_at` (NOT NULL, written by us) plus the metered
# duration: when we do not know when the call ended, we assume the LATEST moment it
# plausibly could have. That direction is deliberate — the TRAI floor is a minimum, so a
# guess that lands late retains slightly too long (safe) while a guess that lands early
# deletes a recording before its 90 days are up (the violation that cannot be undone).
#
# Rows that DO carry `ended_at` are unaffected: COALESCE returns it, and every predicate
# below behaves exactly as it did before.
def _call_clock(alias: str) -> str:
    return (
        f"COALESCE({alias}.ended_at, "
        f"{alias}.created_at + make_interval(secs => COALESCE({alias}.duration_s, 0)))"
    )


_CLOCK = _call_clock("c")

# Counter keys, so a caller (and the log line) always sees the same shape.
_EMPTY_TOTALS: Mapping[str, int] = {
    "recordings": 0,
    "transcripts": 0,
    "summaries": 0,
    # Knowledge-gap quote columns marked on the TRANSCRIPT clock, counted across both
    # tables (the per-call occurrence and the aggregate's example). Counted in COLUMN
    # GROUPS rather than rows, because one occurrence and one aggregate can hold the same
    # sentence and "we forgot the words" is the fact worth reporting, not the row count.
    "knowledge_gap_quotes": 0,
    "leads": 0,
    # The team's notes on leads the lead clock emptied (W7.2).
    "lead_notes": 0,
    "extractions": 0,
    # Delivered webhook bodies (D-23): one object deleted and its `payload_ref` cleared.
    "delivery_bodies": 0,
    # Archived raw vendor documents (D-126) destroyed on the tenant's own
    # `engine_payload` policy (D-179). Counted in OBJECTS, not calls, because one call
    # can hold several — the engine fires a document per status transition.
    "engine_payloads": 0,
    # Superseded knowledge-base versions deleted on the tenant's `kb` policy (D-179).
    # Counted in SOURCES (versions), not chunks: "three old versions of your price list
    # were forgotten" is the sentence a client understands.
    "kb_versions": 0,
    # Recording objects destroyed for an erasure that could not lawfully destroy them
    # when it ran (migration 9c1d3e7a05f4). Counted apart from `recordings` on purpose:
    # one is a retention period ending, the other is a DPDP obligation finally being
    # discharged, and a single number would hide whether erasures are actually completing.
    "recording_holds": 0,
    # Copilot memory rows deleted on the tenant's `copilot_memory` policy (migration
    # d4a9c17e6b02). Counted in ROWS rather than conversations: one row is one exchange or
    # one distilled fact, and there is no durable notion of a conversation to count.
    "copilot_memories": 0,
    # Pip's answer outcomes and thumbs (D-937), on the same `copilot_memory` clock.
    "copilot_outcomes": 0,
    # Copilot CONVERSATION turns (migration c7e0b2a94f13, D-540) deleted on the tenant's
    # own `transcript` clock — the founder's decision, "the same clock as call
    # transcripts", so it shares a category rather than getting one. Counted apart from
    # `copilot_memories` because they answer different questions: one is what the
    # assistant still knows, the other is what a person could still scroll back to.
    "copilot_turns": 0,
    # Caller-data vector projections forgotten on their own category's clock (D-503), and
    # the distilled facts that went with them. Counted apart from every other arm because
    # they are the only copies of a caller's words that are not readable prose — nobody
    # notices their absence, and nobody notices their survival either, which is exactly why
    # they get their own number.
    "caller_vectors": 0,
    "caller_memories": 0,
    # Promised call-backs stopped and forgotten, on the TRANSCRIPT clock
    # (`DERIVED_COPIES`). Counted apart from `campaign_contacts` below even though the two
    # statements are twins, because they answer different questions on a certificate: one
    # is "you were taken off a list somebody uploaded", the other is "the call we promised
    # you will not happen".
    #
    # ⚠ THIS KEY USED TO BE UNSETTABLE BY A SWEEP. It sat here with that comment while
    # only the tenant-erasure path ever wrote a number into a key of this name — in a
    # sweep it was permanently 0, which reads as "nothing expired" and is not the same
    # sentence as "no arm exists". The arm exists now (see `_CALLBACK_EXPIRE_SQL`), so the
    # zero means what the rest of this map's zeros mean.
    "scheduled_callbacks": 0,
    # Uploaded campaign contacts anonymized on the CRM clock (`DERIVED_COPIES`). Counted in
    # ROWS, which is one person each: the number a client recognises about their own
    # upload, and the number a data principal's question is about.
    "campaign_contacts": 0,
    # Follow-up runs whose number was anonymized on the CRM clock (`DERIVED_COPIES`).
    "follow_up_runs": 0,
    # Handover briefs cleared on the TRANSCRIPT clock (`DERIVED_COPIES`). Counted in ROWS
    # rather than in columns, unlike `knowledge_gap_quotes`: both columns of one attempt
    # are one model's account of one conversation, and clearing them is one act.
    "handoff_briefs": 0,
    # Calls whose content at the voice platform was queued for deletion (D-798): newly past
    # the tenant's recording or transcript period, or still owed a day after an earlier
    # request. Counted in CALLS queued, not deleted: the deletion is a job after this tick.
    "engine_content_queued": 0,
    # Contact erasures held back for our recording copy (D-810) queued again; the job
    # deletes the contacts once the copy is ours or the floor has passed.
    "engine_contact_erasures_requeued": 0,
    # Erased accounts whose data at the voice platform is still owed its deletion (D-922)
    # queued again: a job that waited on our recording copy or a rented number, or gave up.
    "engine_tenant_erasures_requeued": 0,
    "deferred": 0,
}


def _hash(value: str) -> str:
    """Hashes go in the proof so a later audit can verify WHICH rows were erased
    without the proof itself carrying the personal data (that would defeat the point)."""
    return hashlib.sha256(value.encode()).hexdigest()[:32]


async def _due_tenants() -> list[UUID]:
    """Every tenant that CAN hold call data — resolved from the global bridge table.

    The sweep used to enumerate `organizations` and open a tenant session for every one
    of them, so the nightly tick cost grew with the client list rather than with the
    data: on the development database that is ~16k organizations and ~3 minutes of
    round-trips, almost all of it spent asking tenants with no calls whether they had
    any expired calls.

    `engine_agent_routes` is the SAME non-tenant-scoped bridge `ingest_engine_event`
    and the stall alarm use, and it exists precisely so a cross-tenant resolution needs
    no RLS exemption and no admin role (hard rule 1, `db/registry.py`). A call row is
    only ever created for an agent the engine knows — `publish_agent` writes the route
    in the transaction that mints the ref — so every tenant with calls, transcript
    turns, extractions or call-sourced leads is in this set.

    Deliberately unfiltered on `active` AND on `organizations.deleted_at`: offboarding
    is where the countdown STARTS (FLOWS §9), so a churned tenant is exactly the one
    whose rows must keep ageing out. Deactivating an agent must not freeze its calls in
    time either.

    THE LEADS HOLE, AND WHY IT IS CLOSED AT THE OTHER END. This set is a superset for
    anything involving a CALL by construction — a call row only exists for a published
    agent. Leads were the exception: `ingest/service.py` writes the lead BEFORE the
    dial, so a tenant whose agent was never published could keep a lead (on the consent
    or compliance-gate exits, which return before the dial and therefore commit) and
    appear in no worklist, and its `lead` TTL would never run.

    Three fixes were weighed and the sweep is deliberately NOT where any of them went:

    - *Sweep churned/suspended/soft-deleted organizations too.* Rejected on the merits
      before cost: it does not fix this. The tenant in the hole is typically ACTIVE — a
      live client mid-onboarding, not a churned one — so an org-status arm misses the
      population it is aimed at, while re-introducing `admin_session` into a worker that
      the previous round deliberately took it out of. Wrong answer, high price.
    - *A global presence row written by the ingest path.* The correct shape in the
      abstract, and expensive in the concrete: any cross-tenant worklist table must be
      exempt from tenant RLS (this one and `audit_log` are the only two that are, and
      `db/registry.RLS_EXEMPT_TENANT_COLUMNS` is pinned in a test precisely so a third
      costs a visible argument). It buys a second bridge to keep in step with the first,
      to cover a state the platform should not be in.
    - *Accept the invariant — and stop assuming it, enforce it.* Taken. `ingest_lead`
      now makes the refusal `dispatch_call` was already making one step earlier, in
      front of the INSERT rather than behind it, so a lead is never written for an agent
      with no `engine_agent_ref`. `publish_agent` writes that column and this table in
      one transaction, so "the tenant holds a lead" now implies "the tenant is in this
      set", for every lead source: webhook leads by that refusal, call-sourced leads by
      construction.

    Said the way a compliance reviewer would: no personal data reaching this platform
    THROUGH A CALL OR A LEAD enters it without the retention sweep being able to expire
    it later. `tests/schema_hardening_3_test.py` is that sentence as executable tests.

    **AND THAT SENTENCE USED TO BE WRITTEN WITHOUT ITS FIRST CLAUSE, WHICH MADE IT
    FALSE (D-368).** It was true of every category that existed when it was written;
    D-179 then added `kb`, and a knowledge source is the one expirable artefact a
    tenant can hold WITHOUT ever publishing an agent. `kb/service.reject_source` moves
    a source `pending_approval → rejected` with no engine involvement at all, so a
    tenant that uploads a document, has it refused, and never publishes has:

        * six `retention_policies` rows, `kb` among them at 365 days, written by
          `admin/service._create_tenant_root` in the transaction that mints the org;
        * a `kb_sources` row that `_KB_EXPIRABLE` matches exactly; and
        * NO `engine_agent_routes` row, so it is not in this list and its nightly
          sweep never runs.

    Measured, not reasoned: `sweep_tenant()` called directly on such a tenant returns
    `{'kb_versions': 1}` and removes both the source and its chunks, so the sweep ARM is
    correct and only the WORKLIST cannot reach it. The population is bounded to
    `rejected` — `archived` is only ever produced by `_detach_superseded`, i.e. by a
    publish, which mints the route — but "bounded" is not "empty", and a `kb_documents`
    row holds whatever the client uploaded.

    **CLOSED, BY A THIRD ROUTE NEITHER OF THE TWO THIS DOCSTRING WEIGHED (migration
    b2e6f10c94d7).** Both of those were rejected on their costs and both rejections
    stand: reading `kb_sources.tenant_id` across tenants needs an RLS exemption on a
    table that holds CLIENT CONTENT, where the existing tenant-carrying entries hold
    routing keys and a hash chain; and walking `organizations` under `admin_session`
    (the shape `qa_sampling.draw_qa_samples` uses) reinstates exactly the per-tenant
    fan-out D-57 and P6.2 removed from this job.

    The third route is to store the FACT rather than derive it: `retention_worklist`
    holds one row per (tenant, reason) — a tenant id, a reason from a closed CHECK,
    and a timestamp. `kb_sources` keeps its FORCEd policy untouched, and the new table
    costs NO entry in `RLS_EXEMPT_TENANT_COLUMNS`: its `tenant_isolation` policy is the
    strict own-tenant form, and a second `FOR SELECT` policy widens reads to sessions
    with no tenant GUC — which is this function and nothing else. Both consult the GUC,
    so hard rule 1's guardrail judges it by the ordinary rule.

    A DATABASE TRIGGER writes it, on INSERT into `kb_sources`, which is what answers
    this docstring's own objection to a presence table — "a second bridge to keep in
    step with the first". There is nothing to keep in step: the sentence *a tenant that
    holds a knowledge source is in the retention worklist* is enforced for every writer
    of that table, present and future, the way hard rule 4's ledgers are enforced. The
    trigger is deliberately not conditioned on `status`, because the failure directions
    are not symmetric — registering a tenant with nothing expired costs one cheap probe
    a night, and missing one costs a DPDP obligation.

    What enforcement cannot do is reach BACKWARD — and that is why the KB half was
    closed by a migration rather than by a code change: `b2e6f10c94d7` backfills
    `retention_worklist` from every existing `kb_sources` row, as the owner role, in the
    same transaction that installs the trigger. The LEADS half has no equivalent, because
    its closure was an ingest-time refusal and a refusal cannot un-write a row. Leads
    written under the old ordering are still outside this set, and this worker cannot
    even count them: it holds no admin role, and an `untenanted_session` reading `leads`
    is fail-closed and returns zero rows — so "how much residue is there?" is not a
    question the sweep can answer about itself, and a self-check here would be a
    comforting no-op. It is one query in the admin realm, where a cross-tenant read is
    audited and belongs:

        SELECT count(*) FROM leads l WHERE NOT EXISTS (
          SELECT 1 FROM engine_agent_routes r WHERE r.tenant_id = l.tenant_id);

    and the alert that catches a recurrence is that count trending UP — flat is residue,
    rising means something started writing leads outside a published agent again.
    """
    async with untenanted_session() as session:
        rows = (
            (
                await session.execute(
                    # TWO GLOBAL TABLES, UNIONed, and neither read needs an admin role:
                    # `engine_agent_routes` covers everything a CALL can produce (a call
                    # row only exists for a published agent) and `retention_worklist`
                    # covers what a tenant can hold without ever publishing — today, a
                    # knowledge source (D-368, migration b2e6f10c94d7). `UNION` rather
                    # than `UNION ALL` because a tenant in both is one tenant; the sweep
                    # is idempotent per tenant, but a doubled worklist would double the
                    # tick's cost and make the "tenants swept" figure lie.
                    #
                    # ORDER BY, and it is not cosmetic (P6.2). Without it the order is
                    # planner-dependent, so WHICH tenants a sweep reaches before it hits
                    # its row budget — or, before the isolation below existed, before an
                    # error aborted the rest — varied night to night for reasons nobody
                    # could reproduce. A stable order makes "tenant X was not swept" a
                    # question with an answer.
                    text(
                        "SELECT tenant_id FROM engine_agent_routes "
                        "UNION SELECT tenant_id FROM retention_worklist "
                        "ORDER BY tenant_id"
                    )
                )
            )
            .scalars()
            .all()
        )
    return [UUID(str(row)) for row in rows]


# WHICH KNOWLEDGE-BASE VERSION MAY BE FORGOTTEN — written once, read by the probe and by
# the sweep statement, because a probe that answers a different question from the
# statement it gates is a tick that reports work and then does none (or the reverse).
#
# Three conditions, and each one is refusing a different way of getting this wrong:
#
#   `is_active = false`   — never the LIVE version. That is the content the agent
#                           answers from; expiring it is an outage we caused, and the
#                           period a client keeps their own working knowledge for is the
#                           length of the engagement, not a TTL. The tenant-erasure path
#                           is what ends it.
#   `status IN (...)`     — only ARCHIVED (superseded by a later publish) and REJECTED
#                           (an operator refused it). A draft still moving through the
#                           approval gate — `uploaded`, `parsed`, `pending_approval` — is
#                           work in progress, and deleting somebody's unsubmitted upload
#                           on an age rule would be a surprise rather than a retention
#                           policy.
#   no `engine_kb_ref`    — the engine must have given the copy back first. A superseded
#                           version has its handle CLEARED on detach
#                           (`kb/service._detach_superseded`), so a handle still recorded
#                           means a detach that never completed — the residue
#                           `_undo_attach` documents itself as leaving (D-488 renamed it
#                           from `_reattach_after_failed_publish` when the publish order
#                           reversed; the residue is the same). Deleting our rows
#                           then would destroy the only record that can address the
#                           engine's copy, which is the D-126 failure shape on a
#                           different table. Those rows are the reconciliation sweep's
#                           (D-158) to resolve, and this arm leaves them alone.
_KB_EXPIRABLE = (
    "s.is_active = false AND s.status IN ('archived', 'rejected') "
    # D-519 moved the handle out of `kb_documents.meta` and into `engine_kb_routes`; the
    # condition is the same one and it is now a primary-key lookup rather than a walk of
    # every chunk of every version. Deliberately NOT scoped to one `engine`: the question
    # here is "does ANY engine still hold a copy of this", and expiring a row while a
    # retired adapter's account still serves it is the same destroyed-record failure.
    "AND NOT EXISTS (SELECT 1 FROM engine_kb_routes r WHERE r.source_id = s.id)"
)


# The probe. ONE statement that reads the tenant's policies AND answers "is there
# anything expired under this policy?" for each of them, so a tenant with nothing to do
# costs a single round trip instead of four blind UPDATEs that match zero rows.
#
# Each arm covers the category's OWN table and its derived copies (see DERIVED_COPIES),
# because a tick that skipped the category would skip those too.
_PROBE_SQL = f"""
SELECT r.data_category, r.ttl_days, r.action,
  CASE r.data_category
    WHEN 'recording' THEN EXISTS (
      SELECT 1 FROM calls c
      WHERE (c.recording_url IS NOT NULL OR c.transfer_recording_url IS NOT NULL)
        AND {_CLOCK} < now() - make_interval(days => GREATEST(r.ttl_days, :floor)))
    WHEN 'transcript' THEN EXISTS (
      SELECT 1 FROM transcript_turns t JOIN calls c ON c.id = t.call_id
      WHERE {_CLOCK} < now() - make_interval(days => r.ttl_days)
        AND (r.action = 'delete' OR t.text <> :mark))
      OR EXISTS (
      SELECT 1 FROM calls c
      WHERE (c.summary IS NOT NULL OR c.summary_local IS NOT NULL
        OR c.headline IS NOT NULL OR c.next_step IS NOT NULL OR c.goal_reason IS NOT NULL
        OR c.insights IS NOT NULL)
        AND {_CLOCK} < now() - make_interval(days => r.ttl_days))
      -- The vector projection of the TRANSCRIPT scopes, on this same clock (D-503). Asked
      -- in the PROBE and not only in the arm, because a category the probe reports as
      -- having no work is a category whose arms never run: the projection would then be
      -- expired only on the ticks where some OTHER transcript copy happened to be due.
      --
      -- `caller_memories` USED TO BE PROBED HERE TOO and is not any more (D-507): the arm
      -- that sweeps it moved to the `caller_memory` category below, so asking about it on
      -- this clock would report work the transcript arm cannot do — a tick where the
      -- transcript period has elapsed and the memory period has not would run four
      -- statements that match nothing and report a sweep that swept nothing.
      OR EXISTS (
      SELECT 1 FROM caller_chunks cc
      WHERE cc.retention_category = 'transcript' AND cc.scrubbed_at IS NULL
        AND cc.occurred_at < now() - make_interval(days => r.ttl_days))
      -- THE COPILOT CONVERSATION on the same clock (D-540). Asked in the PROBE and not
      -- only in the arm, for the projection's reason one block up: a category the probe
      -- reports as having no work is a category whose arms never run, so a tenant whose
      -- call transcripts had all already expired would keep console chat for ever.
      OR EXISTS (
      SELECT 1 FROM copilot_conversation_turns ct
      WHERE ct.created_at < now() - make_interval(days => r.ttl_days))
      -- THE HANDOVER BRIEF on the same clock (`DERIVED_COPIES`), asked here for the two
      -- reasons above: a category the probe reports as having no work is a category whose
      -- arms never run. LEFT JOIN and `COALESCE(..., h.started_at)` because
      -- `source_call_id` is nullable — the row is written while the call is still in
      -- progress and only `settle_handoff` back-fills it — and a brief whose call row
      -- never arrived is exactly the one that must not be the row that never expires.
      OR EXISTS (
      SELECT 1 FROM handoff_attempts h LEFT JOIN calls c ON c.id = h.source_call_id
      WHERE (h.reason IS NOT NULL OR h.summary IS NOT NULL)
        AND COALESCE({_CLOCK}, h.started_at) < now() - make_interval(days => r.ttl_days))
      -- THE PROMISED CALL-BACK on the same clock (`DERIVED_COPIES`), asked here for the
      -- reason every OR above it is: a category the probe reports as having no work is a
      -- category whose arms never run, so a tenant whose transcripts had all already
      -- expired would keep a model's note of what a caller wanted for ever.
      --
      -- `requested_at` is the clock and not `created_at` or `updated_at`: it is when the
      -- caller asked, which is the moment the notice they were given is about, and
      -- `updated_at` moves every time the dispatcher touches the row — a retention period
      -- our own retrying can restart is not a retention period (`copilot_memory` names the
      -- same trap). The anonymized prefix is the already-done guard, exactly as in the
      -- lead arm below.
      OR EXISTS (
      SELECT 1 FROM scheduled_callbacks sc
      WHERE sc.requested_at < now() - make_interval(days => r.ttl_days)
        AND left(sc.phone_e164, length(:anon)) <> :anon)
      -- The knowledge-gap quotes (`_GAP_QUOTE_SQL`, `_GAP_EXAMPLE_SQL`), for the same
      -- reason: once the turns are gone nothing else would report them due.
      OR EXISTS (
      SELECT 1 FROM knowledge_gap_occurrences o JOIN calls c ON c.id = o.call_id
      WHERE {_CLOCK} < now() - make_interval(days => r.ttl_days)
        AND (o.question_redacted <> :mark OR o.answer_redacted <> :mark))
      OR EXISTS (
      SELECT 1 FROM knowledge_gaps g
      WHERE g.last_seen_at < now() - make_interval(days => r.ttl_days)
        AND (g.example_question_redacted <> :mark OR g.example_answer_redacted <> :mark))
    WHEN 'lead' THEN EXISTS (
      SELECT 1 FROM leads l
      WHERE l.updated_at < now() - make_interval(days => r.ttl_days)
        AND left(l.phone_e164, length(:anon)) <> :anon)
      OR EXISTS (
      SELECT 1 FROM call_extractions e
      WHERE e.updated_at < now() - make_interval(days => r.ttl_days)
        AND (e.data <> '{{}}'::jsonb OR e.unlisted IS NOT NULL))
      OR EXISTS (
      -- Scoped THROUGH `outbound_webhooks`, never by RLS: `webhook_deliveries` has no
      -- policy of its own (engine webhooks arrive before a tenant is resolved), so this
      -- subquery is the whole of the tenant scoping here, exactly as on the client's own
      -- delivery screen.
      SELECT 1 FROM webhook_deliveries d
      WHERE d.payload_ref IS NOT NULL AND d.direction = 'out'
        AND d.endpoint_id IN (SELECT id FROM outbound_webhooks)
        AND d.created_at < now() - make_interval(days => r.ttl_days))
      OR EXISTS (
      -- The lead scope's vector projection, on the CRM clock (D-503).
      SELECT 1 FROM caller_chunks cc
      WHERE cc.retention_category = 'lead' AND cc.scrubbed_at IS NULL
        AND cc.occurred_at < now() - make_interval(days => r.ttl_days))
      OR EXISTS (
      -- THE UPLOADED CONTACT LIST on the CRM clock (`DERIVED_COPIES`). `created_at` is the
      -- clock: it is when the client handed us these people's numbers, which is what the
      -- period is measured from. NOT `updated_at`, which every dial attempt and every
      -- settlement moves — a campaign that keeps retrying a number would otherwise keep
      -- restarting that person's retention period.
      SELECT 1 FROM campaign_contacts k
      WHERE k.created_at < now() - make_interval(days => r.ttl_days)
        AND left(k.phone_e164, length(:anon)) <> :anon)
      OR EXISTS (
      SELECT 1 FROM follow_up_runs fr
      WHERE fr.status IN ('done', 'stopped')
        AND fr.started_at < now() - make_interval(days => r.ttl_days)
        AND left(fr.phone_e164, length(:anon)) <> :anon)
    WHEN 'engine_payload' THEN EXISTS (
      SELECT 1 FROM calls c
      WHERE c.engine_payload_ref IS NOT NULL
        AND {_CLOCK} < now() - make_interval(days => r.ttl_days))
    WHEN 'kb' THEN EXISTS (
      SELECT 1 FROM kb_sources s
      WHERE {_KB_EXPIRABLE}
        AND s.updated_at < now() - make_interval(days => r.ttl_days))
    -- What the in-app copilot remembers (migration d4a9c17e6b02). `created_at` is the
    -- clock and not `updated_at`: `updated_at` moves when the distillation worker stamps
    -- `distilled_at`, so dating the row from it would restart a person's retention period
    -- because a background job read the row. What the client agreed to is how long we keep
    -- what they typed, measured from when they typed it.
    WHEN 'copilot_memory' THEN EXISTS (
      SELECT 1 FROM copilot_memories m
      WHERE m.created_at < now() - make_interval(days => r.ttl_days))
      -- Pip's answer outcomes and thumbs (D-937), on the same clock.
      OR EXISTS (
      SELECT 1 FROM copilot_answer_outcomes qo
      WHERE qo.created_at < now() - make_interval(days => r.ttl_days))
    -- What an AGENT remembers about a CALLER between calls (D-507). `occurred_at` is the
    -- clock, not `created_at` and not `updated_at`: it is when the caller said the thing,
    -- which is what the notice they were given is about. Dating from `updated_at` would
    -- restart a caller's period because the distiller re-read the row, which is the trap
    -- `copilot_memory` above already names.
    WHEN 'caller_memory' THEN EXISTS (
      SELECT 1 FROM caller_memories cm
      WHERE cm.scrubbed_at IS NULL
        AND cm.occurred_at < now() - make_interval(days => r.ttl_days))
      -- AND THE PROJECTION OF THOSE FACTS, asked separately rather than assumed to follow
      -- the source. The two are scrubbed together by the arm and by both erasure paths,
      -- but they are not the same rows and they can diverge: a fact erased on a §12
      -- request leaves its `caller_memories` row scrubbed, and if the tick that would
      -- have expired the chunks then found no unscrubbed FACT it would report no work and
      -- the vector and the lexemes — the copy of the sentence nobody reads — would stay
      -- on file for as long as nobody looked. Same reason the transcript arm asks twice.
      OR EXISTS (
      SELECT 1 FROM caller_chunks cc
      WHERE cc.retention_category = 'caller_memory' AND cc.scrubbed_at IS NULL
        AND cc.occurred_at < now() - make_interval(days => r.ttl_days))
    ELSE false
  END AS has_work
FROM retention_policies r
"""


async def apply_retention(ctx: dict[str, Any]) -> str:
    """Nightly. Sweeps the tenants that can hold data, under each one's own policies.

    **THIS IS A LEGAL OBLIGATION ON A 24-HOUR CADENCE, and it used to fail in silence**
    (P6.2). Three things compounded: `max_tries` defaulted to 1, one tenant's error
    aborted every tenant after it, and the failure raised something that is not
    `arq.Retry` — so arq finished the job after one attempt with a `logger.exception` and
    nothing alerted. A deploy at 03:40 UTC or one bad row and the night's sweep was gone
    until tomorrow, with the only trace a stack trace in a log stream.

    All three are closed here and in `settings.CRON_JOBS`. What this function now
    guarantees is that a tenant that fails is ONE tenant that failed: the sweep continues,
    the count comes back, and a non-zero count alerts.
    """
    tenants = await _due_tenants()
    # THE WALL CLOCK, and this walk is the one the instrument was MEASURED from
    # (`fleet_walk` names `_due_tenants` in its first paragraph) and the last one to
    # adopt it. Registered at 03:40 with `WorkerSettings.job_timeout` at 300s, the tick
    # was killed at 03:45 by `asyncio.wait_for` — which raises `TimeoutError`, none of
    # the three exceptions arq retries, so the job FINISHED on its first attempt whatever
    # `max_tries` said, and the alert below never ran because it sits after the sweep
    # returns. `_due_tenants` is `ORDER BY tenant_id`, so the unswept tail was the SAME
    # tenants every night: their expired recordings, transcripts, leads and extractions
    # were held past the TTL the DPA states, indefinitely, with nothing red anywhere.
    budget = WalkBudget()
    totals = await sweep_tenants(tenants, budget=budget)
    log.info("retention_sweep", extra={**totals, "tenants_scanned": len(tenants)})
    unreached = totals.get("tenants_unreached", 0)
    if unreached:
        # ITS OWN ALARM, separate from the failure count below, because the two are
        # different sentences to an operator: a failure is a tenant we tried and could not
        # sweep, this is a tenant we never asked at all — so every count in this tick is a
        # floor, and silence would read exactly like a fleet with nothing left to expire.
        # The fix is not a bigger budget: it is that the walk now costs more than one
        # night's window, and the sweep needs splitting across ticks or the fleet sharding.
        alert(
            "WORKER_TERMINAL",
            "retention_sweep_truncated",
            detail=(
                f"tonight's retention sweep reached {totals.get('tenants_scanned', 0)} of "
                f"{len(tenants)} tenant(s) inside its {int(budget.budget.total_seconds())}s "
                f"budget; {unreached} were never swept. The next sweep starts with them, "
                "but until it reaches them their expired recordings, transcripts, leads and "
                "extractions are held past the retention period we publish (DPDP s.8(7))."
            ),
        )
    failed = totals.get("tenants_failed", 0)
    if failed:
        # AFTER the sweep, not instead of it. The tick did what it could for everybody
        # else, and this says how much of tonight's obligation went undischarged — which
        # is the number an operator needs and the one a `logger.exception` per tenant
        # cannot give them. Counts and no ids: the failing tenant's id is already in the
        # per-tenant log line, and an alert body is forwarded further than a log is.
        alert(
            "WORKER_TERMINAL",
            "retention_sweep_incomplete",
            detail=(
                f"{failed} of {len(tenants)} tenant(s) did not complete tonight's "
                "retention sweep. Their expired recordings, transcripts, leads and "
                "extractions are still held; the sweep runs again in 24 hours and will "
                "retry them, so this is a deadline slipping rather than data lost."
            ),
        )
    return json.dumps(totals)


async def sweep_tenants(
    tenant_ids: Iterable[UUID], *, budget: WalkBudget | None = None
) -> dict[str, int]:
    """One tick over an explicit tenant list. Split out from `apply_retention` so the
    resolution step and the sweeping step can be exercised — and costed — separately.

    **THE WALK STOPS ITSELF** (`fleet_walk.WalkBudget`), the shape
    `topup_settlement.scan_tenants` takes: the caller may hand in its own budget so a test
    can pin the bound without waiting for one, and a caller that does not gets the default.
    `tenants_unreached` is the number of tenants the budget cost us, and it is the caller's
    to alarm on — see `apply_retention`, which is where the alarm and its wording live.

    **A FAILED TENANT DOES NOT FAIL THE TICK** (P6.2). This loop had no `try`, so a single
    tenant's database error — a lock timeout, a storage refusal, one malformed policy row
    — ended the sweep for every tenant that had not been reached yet. With no `ORDER BY`
    on the tenant list, which ones those were changed from night to night.

    The shape is `qa_sampling.draw_for_tenants`', which was split out of its own job to
    match this function and got the isolation this one did not: same try, same counter,
    same rule that the id goes in the log and the exception's payload does not — a psycopg
    error string can quote the row that broke it, and these rows name calls (hard rule 6).
    """
    totals = dict(_EMPTY_TOTALS)
    walk = budget or WalkBudget()
    # Materialised so the tick can say how many tenants it did NOT reach. An `Iterable`
    # consumed lazily could report the ones it walked and nothing about the remainder,
    # which is the half of the answer that matters here.
    tenants = list(tenant_ids)
    swept = 0
    failed = 0
    scanned = 0
    async for tenant_id in resumed_walk("retention", tenants, walk):
        scanned += 1
        try:
            counts = await sweep_tenant(tenant_id)
        except Exception:  # one tenant's failure is not the tick's — see the docstring
            log.exception("retention_sweep_tenant_failed", extra={"tenant_id": str(tenant_id)})
            failed += 1
            continue
        if any(counts.values()):
            swept += 1
        for key, value in counts.items():
            totals[key] += value
    totals["tenants_swept"] = swept
    totals["tenants_failed"] = failed
    totals["tenants_scanned"] = scanned
    totals["tenants_unreached"] = len(tenants) - scanned
    return totals


async def sweep_tenant(tenant_id: UUID) -> dict[str, int]:
    """Apply every expired policy for ONE tenant, inside that tenant's RLS context.

    One session, one probe, and a statement only where the probe found work. Counts
    only — no phone number, transcript text or extraction payload is read here or
    logged anywhere (hard rule 6).
    """
    totals = dict(_EMPTY_TOTALS)
    async with tenant_session(tenant_id) as session:
        # FIRST, and outside the policy loop. A scheduled erasure is an obligation this
        # tenant already incurred; it must not be skipped because their `recording` policy
        # row was deleted, nor deferred behind a large expiry batch on a busy tenant.
        totals["recording_holds"], hold_deferred = await _sweep_recording_holds(session)
        totals["deferred"] += int(hold_deferred)

        # CAN THIS DEPLOYMENT STILL ERASE WHAT IT HOLDS? (D-503.) `caller_chunks.
        # subject_ref` is a MAC under a `PLATFORM_KEK`-derived key, so a rotation that
        # dropped an undecodable `PLATFORM_KEK_RETIRED` leaves rows filed under a value
        # `caller_refs()` can no longer produce — a §12 request for that person then matches
        # nothing and reports zero, which is the one failure a certificate must never make.
        # `envelope.build_ring` drops that key with a log line rather than refusing to boot,
        # which is right for a deployment that must keep serving and is why the consequence
        # has to be found HERE instead: the nightly sweep is the right moment, an erasure is
        # the worst one. A handful of rows (one per rotation), so it costs one indexed
        # DISTINCT however large the store is.
        stranded = await unreachable_generations(session)
        if stranded:
            alert(
                "WORKER_TERMINAL",
                "caller_subject_key_unreachable",
                detail=(
                    f"{len(stranded)} caller-data key generation(s) can no longer be "
                    "derived, so every projection and remembered fact filed under them is "
                    "UNREACHABLE BY A DPDP ERASURE: a request for those people would match "
                    "nothing and the certificate would report zero. Restore the retired "
                    "PLATFORM_KEK before answering another erasure request."
                ),
                tenant_id=str(tenant_id),
                generations=str(len(stranded)),
            )

        policies = (
            await session.execute(
                text(_PROBE_SQL),
                {
                    "floor": RECORDING_FLOOR_DAYS,
                    "mark": REDACTED_MARK,
                    "anon": ANONYMIZED_PHONE[:9],
                },
            )
        ).all()
        for category, ttl_days, action, has_work in policies:
            if str(category) == "recording" and int(ttl_days) < RECORDING_FLOOR_DAYS:
                alert(
                    "WORKER_TERMINAL",
                    "retention_below_trai_floor",
                    detail=f"{ttl_days}d",
                    tenant_id=str(tenant_id),
                )
            if not has_work:
                continue
            counts = await _apply_one(
                session,
                tenant_id=tenant_id,
                category=str(category),
                ttl_days=int(ttl_days),
                action=str(action),
            )
            for key, value in counts.items():
                totals[key] += value
        totals["engine_content_queued"] += await _queue_engine_content(
            session,
            tenant_id=tenant_id,
            ttl_days=call_content_days((str(row[0]), int(row[1])) for row in policies),
        )
        totals["engine_contact_erasures_requeued"] += await _release_held_contacts(
            session, tenant_id=tenant_id
        )
        totals["engine_tenant_erasures_requeued"] += await _release_tenant_engine_erasures(
            session, tenant_id=tenant_id
        )
    return totals


#: Calls queued per tenant per tick by each half of `_queue_engine_content`; the next
#: nightly tick takes the rest.
ENGINE_CONTENT_BATCH: Final = 500

#: Calls past the period whose platform content was never queued for deletion. A call our
#: former runtime ran is left out here, not only by `queue_engine_content_deletion`: that
#: call is never marked, so selecting it would put it at the head of every night's batch.
_ENGINE_CONTENT_DUE_SQL = f"""
SELECT c.id FROM calls c
WHERE c.engine_call_id IS NOT NULL AND c.engine_content_delete_requested_at IS NULL
  AND c.engine_call_id NOT LIKE :own_runtime_refs
  AND c.engine_call_id ~ '{DELETED_PER_CALL}'
  AND {_CLOCK} < :cutoff
ORDER BY {_CLOCK} LIMIT :batch
"""

#: Calls queued more than a day ago whose deletion is still not settled: a job that gave
#: up, a call that was live or booked, or recording files the platform still retries.
_ENGINE_CONTENT_OWED_SQL = """
SELECT id FROM calls
WHERE engine_content_delete_requested_at < now() - interval '1 day'
  AND (engine_content_deleted_at IS NULL OR engine_content_recordings_pending > 0)
ORDER BY engine_content_delete_requested_at LIMIT :batch
"""


async def _queue_engine_content(
    session: AsyncSession, *, tenant_id: UUID, ttl_days: int | None
) -> int:
    """Queue the platform's copy of this tenant's calls for deletion: those past the period
    (D-798) and those still owed from an earlier request. Bounded per tick.

    `ttl_days` is the shorter of the tenant's recording and transcript periods
    (`tenancy/engine_retention.call_content_days`): the platform deletes both at once, and
    the shorter promise is the one the client was made."""
    if not deletes_call_content():
        return 0
    queued = 0
    if ttl_days is not None:
        due = (
            (
                await session.execute(
                    text(_ENGINE_CONTENT_DUE_SQL),
                    {
                        "cutoff": datetime.now(UTC) - timedelta(days=ttl_days),
                        "batch": ENGINE_CONTENT_BATCH,
                        "own_runtime_refs": f"{PIPECAT_REF_PREFIX}:%",
                    },
                )
            )
            .scalars()
            .all()
        )
        queued += await queue_engine_content_deletion(
            session, tenant_id=tenant_id, call_ids=list(due)
        )
    owed = (
        (await session.execute(text(_ENGINE_CONTENT_OWED_SQL), {"batch": ENGINE_CONTENT_BATCH}))
        .scalars()
        .all()
    )
    queued += await queue_engine_content_deletion(session, tenant_id=tenant_id, call_ids=list(owed))
    return queued


async def _release_held_contacts(session: AsyncSession, *, tenant_id: UUID) -> int:
    """Queue every contact erasure of this tenant held back for our recording copy again.

    The job, not this sweep, decides whether the copy has landed or the floor has passed
    (`engine_customer_data.erase_engine_contact`), so the rule lives in one place; a run
    that is still too early records nothing new and costs no vendor request. The payload
    carries no subject: the task already names the contacts found."""
    if not deletes_call_content():
        return 0
    requests = await held_contact_erasures(session)
    for request_id in requests:
        # The literal, so `scripts/check_job_wiring` reads the job name at its enqueue site.
        await enqueue_outbox(
            session,
            job="erase_engine_contact",
            payload={"tenant_id": str(tenant_id), "request_id": str(request_id)},
        )
    return len(requests)


async def _release_tenant_engine_erasures(session: AsyncSession, *, tenant_id: UUID) -> int:
    """Queue every tenant erasure of this tenant whose voice-platform deletion is still owed
    (D-922) again. The job decides what is left; a repeat of a finished step costs one 404.
    No numbers ride the payload: the first run recorded the contacts it found."""
    if not deletes_call_content():
        return 0
    requests = await owed_tenant_engine_erasures(session)
    for request_id in requests:
        # The literal, so `scripts/check_job_wiring` reads the job name at its enqueue site.
        await enqueue_outbox(
            session,
            job="erase_tenant_at_engine",
            payload={"tenant_id": str(tenant_id), "request_id": str(request_id)},
        )
    return len(requests)


async def _owe_erasure_letter(session: AsyncSession, *, tenant_id: UUID, request_id: UUID) -> None:
    """The written request to a platform that deletes no single call, sent once this erasure
    commits (`workers/engine_erasure_requests`)."""
    # The literal, so `scripts/check_job_wiring` reads the job name at its enqueue site.
    await enqueue_outbox(
        session,
        job="send_engine_erasure_request",
        payload={"tenant_id": str(tenant_id), "request_id": str(request_id), "engine": "bolna"},
    )


async def _sweep_in_batches(
    session: AsyncSession, statement: str, params: dict[str, Any]
) -> tuple[int, bool]:
    """Run one sweep statement until it stops matching rows or the budget runs out.

    Returns (rows, deferred). Every statement below narrows through a LIMITed,
    oldest-first subselect and leaves its rows no longer matching its own predicate, so
    the loop makes progress and terminates.
    """
    done = 0
    while done < TENANT_ROW_BUDGET:
        batch = min(SWEEP_BATCH_ROWS, TENANT_ROW_BUDGET - done)
        result = await session.execute(text(statement), {**params, "batch": batch})
        affected = rowcount_of(result)
        done += affected
        if affected < batch:
            return done, False
    return done, True


# RECORDINGS — the one sweep arm whose data is BYTES IN A BUCKET, and therefore the one
# that cannot be a single UPDATE either.
#
# WHAT WAS WRONG WITH THE SINGLE UPDATE. This arm used to be `UPDATE calls SET
# recording_url = NULL`, with a comment saying the object-store lifecycle rule removed
# the bytes. It does not, and SEC-COMP §4 says so in terms: `infra/object-lifecycle/` is
# a bucket-wide, prefix-scoped backstop (`recordings/` at 120 days since D-668), static while
# `retention_policies` is per tenant and editable, so it "CANNOT follow the retention
# policy". The consequence was that a tenant's 90-day recording policy expired the
# POINTER at 90 days and left the audio in the bucket for seven years — and once the
# pointer was gone nothing could name the key to delete it sooner. "Recordings are kept
# for 90 days" was true of a column and false of a person.
#
# So the same three-statement shape as the delivery bodies, in the same order and for the
# same reason: SELECT the keys, DELETE the objects, and only then clear the references.
# Clearing first would be one crash away from an object nothing can ever name again.
#
# NO FLOOR CHECK HERE, because the caller already applied one: `_apply_one` computes the
# cutoff from `max(ttl_days, RECORDING_FLOOR_DAYS)`, so every row this selects is past
# the floor by construction. Destroying the bytes at that moment is not the open decision
# SEC-COMP §4 reserves — that one is about audio YOUNGER than the floor, which this
# statement cannot select.
# **BOTH RECORDINGS OF THE CALL, AND THE PREDICATE IS AN `OR` FOR A REASON** (D-533). A
# call that was handed to a person holds two objects; a call whose first leg has already
# been swept but which somehow still holds a transfer object must still be selectable, or
# that object is unreachable for ever. `COALESCE`-ing the two into one column would have
# meant deleting one and clearing both.
_RECORDING_SELECT_SQL = f"""
SELECT c.id, c.recording_url, c.transfer_recording_url FROM calls c
WHERE (c.recording_url IS NOT NULL OR c.transfer_recording_url IS NOT NULL)
  AND {_CLOCK} < :cutoff
ORDER BY {_CLOCK} LIMIT :batch
"""

_RECORDING_CLEAR_SQL = """
UPDATE calls SET recording_url = NULL, transfer_recording_url = NULL, updated_at = now()
WHERE id = ANY(:ids)
"""

# SCHEDULED DESTRUCTIONS — the erasures that were owed and could not yet be performed.
#
# `execute_deletion_request` clears the pointer at any age, so for a recording inside the
# floor it writes a `recording_erasure_holds` row carrying the key and the earliest
# lawful instant instead of losing the handle. This is where that promise is kept.
#
# Swept OUTSIDE the policy loop and unconditionally, not as a fourth arm of the
# `recording` category: a DPDP obligation must not become conditional on the tenant still
# having a retention policy row of the right category. One indexed read per tenant per
# tick, against the partial index the migration created.
_HOLD_SELECT_SQL = """
SELECT id, object_key FROM recording_erasure_holds
WHERE erased_at IS NULL AND erase_after <= now()
ORDER BY erase_after LIMIT :batch
"""

_HOLD_MARK_SQL = """
UPDATE recording_erasure_holds SET erased_at = now() WHERE id = ANY(:ids)
"""

_TRANSCRIPT_DELETE_SQL = f"""
DELETE FROM transcript_turns WHERE id IN (
  SELECT t.id FROM transcript_turns t JOIN calls c ON c.id = t.call_id
  WHERE {_CLOCK} < :cutoff ORDER BY {_CLOCK} LIMIT :batch)
"""

# Anonymize keeps the SHAPE of the conversation (turn count, speakers, timings) for
# analytics while removing every word that was said.
_TRANSCRIPT_ANONYMIZE_SQL = f"""
UPDATE transcript_turns SET text = :mark, text_redacted = :mark, text_en = NULL,
  updated_at = now()
WHERE id IN (
  SELECT t.id FROM transcript_turns t JOIN calls c ON c.id = t.call_id
  WHERE {_CLOCK} < :cutoff AND t.text <> :mark ORDER BY {_CLOCK} LIMIT :batch)
"""

# DERIVED COPY of the transcript, on the transcript's clock. Cleared, never marked:
# `summary` is free prose with no shape worth keeping, and the DPDP erasure path
# already treats it as personal data.
_SUMMARY_SQL = f"""
UPDATE calls SET summary = NULL, summary_local = NULL, headline = NULL, next_step = NULL,
  goal_reason = NULL,
  insights = NULL, updated_at = now() WHERE id IN (
  SELECT c.id FROM calls c WHERE (c.summary IS NOT NULL OR c.summary_local IS NOT NULL
    OR c.headline IS NOT NULL OR c.next_step IS NOT NULL OR c.goal_reason IS NOT NULL
    OR c.insights IS NOT NULL)
    AND {_CLOCK} < :cutoff
  ORDER BY {_CLOCK} LIMIT :batch)
"""

# THE OTHER DERIVED COPY OF THE TRANSCRIPT, on the transcript's clock (`DERIVED_COPIES`).
# The gap detector copies the caller's question and the agent's deflection out of
# `transcript_turns.text_redacted`, so these two tables hold the caller's own sentences.
# Nothing expired them: the category that owns the words they came from stopped at
# `transcript_turns` and `calls.summary`, and a table no category names never expires.
#
# MARKED, NOT CLEARED, unlike `summary` — the columns are NOT NULL, and the mark is what
# `_TRANSCRIPT_ANONYMIZE_SQL` does to the very text these were copied from. Same treatment
# for the same data.
_GAP_QUOTE_SQL = f"""
UPDATE knowledge_gap_occurrences SET question_redacted = :mark, answer_redacted = :mark,
  updated_at = now()
WHERE id IN (
  SELECT o.id FROM knowledge_gap_occurrences o JOIN calls c ON c.id = o.call_id
  WHERE {_CLOCK} < :cutoff
    AND (o.question_redacted <> :mark OR o.answer_redacted <> :mark)
  ORDER BY {_CLOCK} LIMIT :batch)
"""

# The aggregate's example quote, on `last_seen_at` — which is the MAX contributing call's
# clock, so it passes the cutoff exactly when the last call that could have supplied the
# example does. No join is needed and none would be more correct: `_recompute_aggregate`
# takes the example from the most recent contributing call, so `last_seen_at` IS the age
# of the sentence stored here.
_GAP_EXAMPLE_SQL = """
UPDATE knowledge_gaps SET example_question_redacted = :mark,
  example_answer_redacted = :mark, updated_at = now()
WHERE id IN (
  SELECT g.id FROM knowledge_gaps g
  WHERE g.last_seen_at < :cutoff
    AND (g.example_question_redacted <> :mark OR g.example_answer_redacted <> :mark)
  ORDER BY g.last_seen_at LIMIT :batch)
"""

# THE HANDOVER BRIEF, on the transcript's clock (`DERIVED_COPIES`). `workers/handoff.py`
# writes the model's own `reason` and `summary` about a live conversation; they are
# redacted on write and redaction is not erasure — the sentence survives it, and the
# sentence is the caller's account of what they wanted.
#
# CLEARED, NOT MARKED, unlike the gap quotes above and for `_SUMMARY_SQL`'s reason: both
# columns are NULLABLE free prose with no shape worth keeping, so there is nothing for a
# marker to hold open. The ROW stays either way — it is the client's record that a
# handover happened, who took it and how it ended, which is not the caller's data.
#
# THE CLOCK IS `COALESCE(call, started_at)`. `source_call_id` is nullable: the row is
# written while the call is still ringing and only `settle_handoff` back-fills it, so a
# handover whose pipeline never ran has no call to date it from. Dating those from
# `started_at` — our own clock, NOT NULL — is the same fix `_call_clock` made for a
# vendor-supplied `ended_at`: a missing foreign field must not switch a retention
# obligation off.
_HANDOFF_BRIEF_SQL = f"""
UPDATE handoff_attempts SET reason = NULL, summary = NULL, updated_at = now()
WHERE id IN (
  SELECT h.id FROM handoff_attempts h LEFT JOIN calls c ON c.id = h.source_call_id
  WHERE COALESCE({_CLOCK}, h.started_at) < :cutoff
    AND (h.reason IS NOT NULL OR h.summary IS NOT NULL)
  ORDER BY COALESCE({_CLOCK}, h.started_at) LIMIT :batch)
"""

# Never a DELETE: leads carry FKs from lead_events and are referenced by calls.
# Anonymizing keeps the funnel countable and removes the person.
#
# The "already anonymized?" guard is the ANONYMIZED PHONE PREFIX, not the name. Keying
# it on `name IS NOT NULL` skipped every lead whose caller never gave a name — those
# rows still carry the phone number and the whole extraction payload, and they are
# exactly the rows the TTL exists for.
#
# The suffix is the UUID's random TAIL: its head is a UUIDv7 timestamp bucket shared by
# every lead written in the same minute, and `uq_leads_tenant_id_phone_e164_agent_id`
# refuses two of them on one placeholder (see `_erase_campaign_contacts`).
_LEAD_SQL = """
UPDATE leads SET phone_e164 = :anon || right(replace(id::text, '-', ''), 12), name = NULL,
  data = '{}'::jsonb, deleted_at = COALESCE(deleted_at, now()), updated_at = now()
WHERE id IN (
  SELECT id FROM leads WHERE updated_at < :cutoff
    AND left(phone_e164, length(:anon)) <> :anon ORDER BY updated_at LIMIT :batch)
"""

# The team's notes on a lead (W7.2) end with the lead: once `_LEAD_SQL` has anonymized it,
# its notes are deleted. Keyed on the anonymized prefix rather than on `updated_at`, because
# `_LEAD_SQL` sets `updated_at = now()` on the rows it empties.
_LEAD_NOTE_SQL = """
DELETE FROM lead_notes WHERE id IN (
  SELECT n.id FROM lead_notes n JOIN leads l ON l.id = n.lead_id
  WHERE left(l.phone_e164, length(:anon)) = :anon ORDER BY n.created_at LIMIT :batch)
"""

# DERIVED COPY of the transcript that is ALSO the client's CRM — the caller's name,
# their callback number and every extracted field. On the lead clock, so the client
# keeps what they bought for as long as their lead policy says, and no longer.
# `moments` is cleared with `data` and by the same predicate. A key-moment label is
# DERIVED from the transcript and names what the caller said and when — "Caller asked not
# to be called again", and, for a model-authored one, a sentence quoting them. Leaving it
# behind after the extraction is emptied would be a second copy of the erased thing,
# surviving under a column nobody thought of: the D-126 shape, on a column added later.
# The predicate still keys on `data` alone so the sweep's batching is unchanged and a row
# whose data is already empty is not re-visited forever.
#
# `scrubbed_at` IS THE FACT THIS SWEEP CREATES, so this sweep records it (f2a6d81b39c4).
# An emptied row is byte-identical to one where the agent ran and captured nothing, and
# those two are opposites: the weekly knowledge digest reads this table to answer "which
# required fields does the agent keep missing", and without the stamp a tenant whose lead
# retention is shorter than the digest's seven-day window was told a working agent had
# missed a field on calls where it had not. Set here rather than derived downstream
# because every available derivation (`updated_at` moved, `errors IS NULL`,
# `moments IS NULL`) is a heuristic, and `kb/patterns.py` refuses heuristics for exactly
# the reason they fail here: they are wrong in both directions and their limits cannot be
# written down. Note it rides in the SAME statement as the emptying, so there is no window
# in which a row is scrubbed and unmarked.
# COPILOT MEMORIES (migration d4a9c17e6b02) on the tenant's own `copilot_memory` clock.
#
# A DELETE, and the only DELETE in this sweep — every other arm anonymizes or clears a
# column, because every other arm's row is load-bearing for something else (a call keeps
# its metering, a lead keeps the funnel countable, an extraction keeps the digest's
# denominator). A memory row is load-bearing for nothing: it exists to be read back into a
# prompt, and an emptied one would be read back saying nothing while still costing tokens.
# `copilot_memories` is not in `db/registry.APPEND_ONLY_TABLES` precisely because of this.
#
# `created_at` is the clock — see the probe arm: `updated_at` moves when the distillation
# worker stamps `distilled_at`, and a retention period a background job can restart is not
# a retention period.
_COPILOT_MEMORY_SQL = """
DELETE FROM copilot_memories
WHERE id IN (
  SELECT id FROM copilot_memories WHERE created_at < :cutoff
  ORDER BY created_at LIMIT :batch)
"""


# Pip's answer outcomes (D-937) on the same `copilot_memory` clock, by `created_at`: a
# vote moves `updated_at`, and a vote must not restart a retention period.
_COPILOT_OUTCOME_SQL = """
DELETE FROM copilot_answer_outcomes
WHERE id IN (
  SELECT id FROM copilot_answer_outcomes WHERE created_at < :cutoff
  ORDER BY created_at LIMIT :batch)
"""

# COPILOT CONVERSATION TURNS (migration c7e0b2a94f13) on the tenant's own `transcript`
# clock — the founder's decision that a console conversation is kept no longer than a call
# transcript, so it reuses that category rather than adding a seventh.
#
# A DELETE, and `action` is not read, for `_COPILOT_MEMORY_SQL`'s reason: there is no
# anonymised form of a sentence, and a blanked turn is a bubble that still renders and
# still says nothing. A policy row saying `anonymize` therefore deletes — which is also
# what the `transcript` category's OWN `anonymize` does to a turn's text one arm above.
#
# THIS IS THE BACKSTOP, NOT THE MECHANISM. Almost every one of these rows is already gone:
# the conversation is cleared when its owner's last session ends (`copilot/session_run.py`,
# and `apps/workers/copilot_transcript.py` is what observes it). What reaches this arm is
# the residue — a tenant whose sweep has been failing, a row orphaned by a clock skew — and
# a client's published retention promise has to be true of the residue too.
#
# `created_at` is the clock, and nothing here ever moves it: these rows are never updated.
_COPILOT_TURN_SQL = """
DELETE FROM copilot_conversation_turns
WHERE id IN (
  SELECT id FROM copilot_conversation_turns WHERE created_at < :cutoff
  ORDER BY created_at LIMIT :batch)
"""


_EXTRACTION_SQL = """
UPDATE call_extractions
   SET data = '{}'::jsonb, moments = NULL, errors = NULL, needs_review = NULL,
       unlisted = NULL, scrubbed_at = now(), updated_at = now()
WHERE id IN (
  SELECT id FROM call_extractions WHERE updated_at < :cutoff
    AND (data <> '{}'::jsonb OR unlisted IS NOT NULL)
  ORDER BY updated_at LIMIT :batch)
"""


# THE TWO TABLES THAT HAD NO RETENTION CLOCK AT ALL, and the reason they are two
# statements next to each other rather than one.
#
# `campaign_contacts` and `scheduled_callbacks` were reachable ONLY by an erasure: a data
# principal had to ask. Everything else in this file ages out on its own, so an uploaded
# contact list and a promised call-back were the only two stores of somebody else's
# personal data this product kept for ever — and they are the two whose subjects are least
# likely to ask, because a person on a list that was never dialled does not know we hold
# them. DPDP §8(7) is a duty on us, not a service we perform on request.
#
# NEITHER GETS A NEW CATEGORY. See `DERIVED_COPIES` for the argument in full: the number a
# new category needs is a DPA term the founder owns (hard rule 11 forbids inventing one),
# the caller-facing notice renders only categories it has a label for, and the periods
# these two ride are already agreed with the client and already published. What each one
# IS decides which clock it rides — the client's own uploaded CRM list on the CRM clock,
# one model-written sentence about one call on the clock of that call's words.
#
# WHY THESE ARE NOT `_CAMPAIGN_CONTACT_ERASE_SQL` AND `_CALLBACK_ERASE_SQL` WITH A
# DIFFERENT PREDICATE, which was tried first and is wrong in one specific way: those
# statements answer a §12 request and force a TERMINAL row's status as well as a live
# one's, because an erasure's job is to leave nothing claimable and it may rewrite a
# campaign's own history to do it. An expiry may not. A contact that was dialled and
# completed three years ago is the client's record of their own campaign, and a retention
# period elapsing must not silently turn it into "blocked" — the same rule the gap tables
# and the handover brief are swept under (mark the words, keep the fact that it happened).
# So: identical column lists, identical anonymization, and one deliberate difference each,
# stated on the line it is on.

#: THE UPLOADED CONTACT LIST, expired in place on the CRM clock.
#:
#: Never a DELETE, for `_LEAD_SQL`'s reason as `_erase_campaign_contacts` states it: a
#: running campaign counts its own rows to decide when it is finished.
#:
#: `status` MOVES ONLY FROM `pending`. That is the expiry/erasure difference: a `pending`
#: row is the one the dispatcher claims (`campaign_dispatch` selects `status = 'pending'`),
#: so leaving it pending after blanking the number would queue a dial against a string that
#: is not a phone number. Every other status is settled history and is left exactly as the
#: client's own campaign report shows it.
#:
#: A `dialing` ROW IS SKIPPED until its call settles, and the next sweep takes it. Its
#: number is on a call in flight, and the ladder returns an unanswered one to `pending`: a
#: row blanked while `dialing` came back as a claimable contact whose "phone number" was
#: this placeholder, which the dispatcher then handed to the gate and the engine.
#:
#: THE SUFFIX IS THE UUID'S TAIL AND NOT ITS HEAD, which is the one thing about these
#: two statements a reader must not copy from the version that shipped: a UUIDv7's leading
#: hex characters are a timestamp bucket and collide for every row written in the same
#: minute, and `uq_campaign_contacts_campaign_id_phone_e164` then refuses the write. See
#: `_erase_campaign_contacts`, where that cost a whole erasure transaction.
#:
#: `dedupe_hash` USED TO BE BLANKED HERE and the column is gone (`a3f7d21c8b45`). It held
#: `sha256(phone)[:16]`, unsalted, over a ~10^9 space, so leaving it was leaving the number
#: in a form that reverses — which is why it was cleared while it existed and why dropping
#: it was the better answer than clearing it for ever. `custom` is emptied rather than
#: inspected — it is whatever the client pasted beside the number, and we do not know what
#: is in it.
_CAMPAIGN_CONTACT_EXPIRE_SQL = """
UPDATE campaign_contacts
SET phone_e164 = :anon || right(replace(id::text, '-', ''), 12),
    name = NULL,
    custom = NULL,
    status = CASE WHEN status = 'pending' THEN 'dnc_blocked' ELSE status END,
    next_attempt_at = NULL,
    updated_at = now()
WHERE id IN (
  SELECT id FROM campaign_contacts
  WHERE created_at < :cutoff AND left(phone_e164, length(:anon)) <> :anon
    AND status <> 'dialing'
  ORDER BY created_at LIMIT :batch)
"""

#: What a client reads on a call-back this sweep stopped. A DIFFERENT SENTENCE from
#: `CALLBACK_ERASED_REASON` and that is the whole point of the parameter: this person did
#: not ask us for anything, and telling a client they did would be a false statement about
#: a data principal written into the client's own console.
CALLBACK_EXPIRED_REASON = (
    "This call-back was older than the retention period for call records, so the details "
    "were deleted and we did not ring them back."
)

#: THE PROMISED CALL-BACK, expired in place on the TRANSCRIPT clock.
#:
#: `status`/`settled_at` move only on a row that has not settled — the CHECK on this table
#: is `(status IN ('scheduled','dialing')) = (settled_at IS NULL)`, so the two columns move
#: together or not at all, and a `completed` call-back is a record of a call that happened
#: which an expiry must not rewrite (`_erase_scheduled_callbacks` makes the same choice for
#: the same reason).
#:
#: `note` is emptied rather than inspected: it is a model's summary of what a person said
#: on a phone call, which is the class of text this sweep exists to forget.
#: A FOLLOW-UP RUN'S NUMBER, anonymized in place on the CRM clock (`DERIVED_COPIES`), with
#: `_erase_follow_up_runs`' anonymization. Settled runs only, so an expiry never rewrites a
#: run's status or `end_reason` (the client's record of what happened); an open run is at
#: most its own `max_days` (at most `FOLLOW_UP_DAYS_CEILING`) from settling. `started_at` is
#: the clock: `updated_at` moves on every step the runner takes.
_FOLLOW_UP_RUN_EXPIRE_SQL = """
UPDATE follow_up_runs
SET phone_e164 = :anon || right(replace(id::text, '-', ''), 12),
    updated_at = now()
WHERE id IN (
  SELECT id FROM follow_up_runs
  WHERE status IN ('done', 'stopped') AND started_at < :cutoff
    AND left(phone_e164, length(:anon)) <> :anon
  ORDER BY started_at LIMIT :batch)
"""

_CALLBACK_EXPIRE_SQL = """
UPDATE scheduled_callbacks
SET phone_e164 = :anon || right(replace(id::text, '-', ''), 12),
    note = NULL,
    status = CASE WHEN settled_at IS NULL THEN 'cancelled' ELSE status END,
    last_refusal_reason = CASE WHEN settled_at IS NULL
      THEN coalesce(last_refusal_reason, :reason) ELSE last_refusal_reason END,
    settled_at = coalesce(settled_at, now()),
    next_attempt_at = NULL,
    updated_at = now()
WHERE id IN (
  SELECT id FROM scheduled_callbacks
  WHERE requested_at < :cutoff AND left(phone_e164, length(:anon)) <> :anon
  ORDER BY requested_at LIMIT :batch)
"""


# DELIVERED WEBHOOK BODIES (D-23) — the one arm of this sweep whose data lives outside
# Postgres, and therefore the one that cannot be a single UPDATE.
#
# Two statements with a storage call between them, in an order chosen so the failure mode
# is a survivable one: SELECT the keys, DELETE the objects, and only then clear the
# references. Clearing first would be one crash away from an ORPHAN — an object holding a
# lead's name and number that no query, no erasure and no later sweep can ever name
# again. The reverse residue (a reference to an object already deleted) is harmless: the
# read path reports it as gone, and the next tick clears it.
#
# `created_at` is the clock, not `last_at`: the body is what we sent, and a retry three
# days later does not make the payload younger.
_DELIVERY_BODY_SELECT_SQL = """
SELECT d.id, d.payload_ref FROM webhook_deliveries d
WHERE d.payload_ref IS NOT NULL AND d.direction = 'out'
  AND d.endpoint_id IN (SELECT id FROM outbound_webhooks)
  AND d.created_at < :cutoff
ORDER BY d.created_at LIMIT :batch
"""

_DELIVERY_BODY_CLEAR_SQL = """
UPDATE webhook_deliveries SET payload_ref = NULL
WHERE id = ANY(:ids) AND endpoint_id IN (SELECT id FROM outbound_webhooks)
"""

# ARCHIVED RAW ENGINE PAYLOADS (D-126) on the tenant's own clock (D-179). One page of
# calls at a time, oldest first; the destruction itself is `_erase_engine_payloads`,
# unchanged and shared with both erasure paths — this arm supplies the call ids and
# nothing else.
#
# Sharing that function rather than writing a fourth `_sweep_objects_in_batches` call is
# the point: the archive is the one store where the key column names ONE object and the
# prefix can hold several (a document per status transition), so a key-driven sweep would
# leave siblings behind that no later pass could name. There is one definition of "destroy
# a call's archived payloads" and this is a second caller of it.
_PAYLOAD_PAGE_SQL = f"""
SELECT c.id FROM calls c
WHERE c.engine_payload_ref IS NOT NULL AND {_CLOCK} < :cutoff
ORDER BY {_CLOCK} LIMIT :batch
"""

# SUPERSEDED KNOWLEDGE-BASE VERSIONS (D-179). A DELETE, not an anonymize: a chunk of a
# client's price list has no shape worth keeping once its text is gone — the same
# argument `_SUMMARY_SQL` makes for clearing a summary rather than marking it — and a row
# whose `content` was blanked would still be a version the rollback screen offers.
#
# `kb_documents` goes with it by FK CASCADE, which is where the personal data actually
# lives; the source row is deleted too because its `name` is client-authored prose ("Dr
# Rao's Monday clinic") and a tombstone that keeps the title of the thing it forgot is
# not a forgetting.
#
# `updated_at` is the clock, and on an archived row it IS the supersession instant:
# `publish_source` stamps it in the UPDATE that flips `is_active` to false.
_KB_EXPIRE_SQL = f"""
DELETE FROM kb_sources WHERE id IN (
  SELECT s.id FROM kb_sources s
  WHERE {_KB_EXPIRABLE} AND s.updated_at < :cutoff
  ORDER BY s.updated_at LIMIT :batch)
"""


async def _sweep_objects_in_batches(
    session: AsyncSession,
    *,
    select_sql: str,
    finish_sql: str,
    params: dict[str, Any],
    deferred_event: str,
) -> tuple[int, bool]:
    """`_sweep_in_batches` for the arms whose data is BYTES: select, delete, then finish.

    ONE implementation for the three of them — delivered CRM bodies, expiring recordings,
    and the scheduled destructions an erasure deferred. They were not going to be three
    hand-written loops: each one has the same two ways to be wrong (clear the reference
    before the object and you orphan the bytes; treat an outage as "nothing there" and you
    lose them silently), and the second and third copies are where the drift starts.

    `select_sql` returns `(id, object_key, …)` oldest-first under `:batch`: the FIRST
    column is the row id and **every column after it is an object key or NULL**.
    `finish_sql` takes `:ids` and must leave those rows no longer matching `select_sql`, so
    the loop terminates. Returns (rows, deferred).

    **ONE ROW MAY NAME MORE THAN ONE OBJECT, and that widening is what let the transferred
    leg join this machinery instead of getting a second copy of it (D-533).** A call that
    was handed to a person has two recordings — the part the AI handled and the transferred
    leg — and both have to die together, in one batch, before the pointers are cleared. The
    alternative that was rejected was a SELECT emitting one row per object: it would have
    let a call's two objects fall either side of a `LIMIT :batch`, and the clear then nulls
    both pointers while one object is still in the bucket, which is precisely the orphaning
    this function's shape exists to prevent. Keeping the row as the unit keeps that
    property; the only thing that changed is how many keys a row may carry.

    A store that will not answer STOPS this arm rather than failing the tick: every other
    category still expires, the references stay pointing at objects that still exist, and
    the next tick starts from the same oldest rows. Reported as a warning with a reason —
    an alert per tick during an object-store outage would be an alarm nobody reads, and
    nothing here is overdue by an amount that matters within one night. Keys are never
    logged: a delivery-body key contains the subject's row id (hard rule 6).
    """
    done = 0
    while done < TENANT_ROW_BUDGET:
        batch = min(SWEEP_BATCH_ROWS, TENANT_ROW_BUDGET - done)
        rows = (await session.execute(text(select_sql), {**params, "batch": batch})).all()
        if not rows:
            return done, False
        try:
            # EVERY key on the row, not `row[1]` — see the docstring. `None` is a call
            # with no second recording, which is almost all of them.
            await storage.delete_objects(
                [str(key) for row in rows for key in row[1:] if key is not None]
            )
        except storage.StorageUnavailableError as exc:
            log.warning(deferred_event, extra={"reason": str(exc), "pending": len(rows)})
            return done, True
        await session.execute(text(finish_sql), {"ids": [row[0] for row in rows]})
        done += len(rows)
        if len(rows) < batch:
            return done, False
    return done, True


async def _sweep_recording_holds(session: AsyncSession) -> tuple[int, bool]:
    """Destroy the audio of every erasure whose lawful moment has arrived.

    The other half of `execute_deletion_request`'s deferral. Nothing here consults a
    retention policy: `erase_after` was fixed when the hold was written, against the
    call's own clock, and re-deriving it now against a policy the tenant may since have
    lengthened would let a client postpone somebody's erasure by editing a setting.
    """
    return await _sweep_objects_in_batches(
        session,
        select_sql=_HOLD_SELECT_SQL,
        finish_sql=_HOLD_MARK_SQL,
        params={},
        deferred_event="recording_hold_erasure_deferred",
    )


async def _sweep_engine_payloads(
    session: AsyncSession, *, tenant_id: UUID, cutoff: datetime
) -> tuple[int, bool]:
    """Destroy the archived vendor documents of every call past this tenant's TTL.

    Returns (objects, deferred). Pages calls oldest-first and hands each page to
    `_erase_engine_payloads`, which lists the `{tenant}/{call}` prefix, deletes what it
    finds and clears the references in the same transaction — so a page stops matching
    this statement and the loop terminates.

    A store that will not answer STOPS this arm rather than failing the tick, exactly as
    `_sweep_objects_in_batches` does and for the same reason: every other category still
    expires, no reference is cleared over a surviving object, and the next tick starts
    from the same oldest calls. The erasure path makes the opposite choice — there a
    refusal RAISES, because a certificate must not claim a destruction that did not
    happen — and the asymmetry is deliberate: a sweep that is one night late owes nobody
    a document.

    TWO COUNTERS, because they count different things and conflating them would make the
    budget meaningless: `objects` is what this arm reports (one call can hold several
    archived documents), and `calls` is what the per-tenant row budget bounds. A single
    counter would let a tenant whose references all name absent objects walk their whole
    call table in one tick while reporting zero, which is the opposite of what the budget
    is for.
    """
    objects = 0
    calls = 0
    while calls < TENANT_ROW_BUDGET:
        batch = min(SWEEP_BATCH_ROWS, TENANT_ROW_BUDGET - calls)
        page = (
            (await session.execute(text(_PAYLOAD_PAGE_SQL), {"cutoff": cutoff, "batch": batch}))
            .scalars()
            .all()
        )
        if not page:
            return objects, False
        call_ids = [UUID(str(row)) for row in page]
        try:
            objects += await _erase_engine_payloads(session, tenant_id=tenant_id, call_ids=call_ids)
        except storage.StorageUnavailableError as exc:
            log.warning(
                "engine_payload_expiry_deferred",
                extra={"reason": str(exc), "pending": len(call_ids)},
            )
            return objects, True
        # AFTER the objects are gone, and this is what makes the loop terminate rather
        # than being tidiness. `_erase_engine_payloads` returns early — clearing nothing —
        # when the prefix holds no objects, and that state is REACHABLE: `archive_payload`
        # commits the reference BEFORE the PUT, so a worker that died in between left a
        # reference naming an object that never existed. Those rows would match this
        # page's SELECT for ever. The statement is idempotent with the one inside the
        # erasure helper, and it can only ever clear a reference whose object has already
        # been deleted or was never written.
        await session.execute(
            text(
                "UPDATE calls SET engine_payload_ref = NULL, updated_at = now() "
                "WHERE id = ANY(:ids) AND engine_payload_ref IS NOT NULL"
            ),
            {"ids": call_ids},
        )
        calls += len(call_ids)
        if len(call_ids) < batch:
            return objects, False
    return objects, True


async def _apply_one(
    session: AsyncSession, *, tenant_id: UUID, category: str, ttl_days: int, action: str
) -> dict[str, int]:
    counts = dict(_EMPTY_TOTALS)
    if category == "consent_log":
        # Append-only ledger (hard rule 4). The category exists in the table so the
        # policy is explicit rather than forgotten, but nothing expires it on a timer.
        return counts

    if category == "recording":
        effective = max(ttl_days, RECORDING_FLOOR_DAYS)
        cutoff = datetime.now(UTC) - timedelta(days=effective)
        # The AUDIO goes, then the pointer. Keeping the call row keeps its metering
        # intact; keeping the bytes would make "recordings are kept for N days" a
        # statement about a column (see `_RECORDING_SELECT_SQL`).
        counts["recordings"], deferred = await _sweep_objects_in_batches(
            session,
            select_sql=_RECORDING_SELECT_SQL,
            finish_sql=_RECORDING_CLEAR_SQL,
            params={"cutoff": cutoff},
            deferred_event="recording_expiry_deferred",
        )
        counts["deferred"] += int(deferred)
        return counts

    cutoff = datetime.now(UTC) - timedelta(days=ttl_days)

    if category == "engine_payload":
        # `action` is not read, and the reason is worth stating rather than leaving as a
        # silent omission: the archive is an opaque vendor document in an object store.
        # There is no anonymized form of it — we do not parse it, and a partially
        # rewritten copy of the engine's own record would be worth less than either
        # keeping it or destroying it. A policy row saying `anonymize` therefore destroys,
        # and SEC-COMP §4 says so in the words a client reads.
        counts["engine_payloads"], deferred = await _sweep_engine_payloads(
            session, tenant_id=tenant_id, cutoff=cutoff
        )
        counts["deferred"] += int(deferred)
        return counts

    if category == "copilot_memory":
        # `action` is not read, for the `kb` arm's reason: a memory row is free prose, so
        # there is no shape left once the words are gone, and a blanked row would still be
        # returned by `copilot/memory.recall`, still cost prompt tokens and still say
        # nothing. A policy row saying `anonymize` therefore deletes.
        #
        # BOTH KINDS, one predicate. A semantic fact is DERIVED from episodes that are
        # themselves expiring, so keeping it past their clock would be the D-126 shape on a
        # new table: the retelling outliving the thing it retold. It is dated from its own
        # `created_at`, which is when the worker learned it, so a fact re-learned from a
        # later conversation gets a fresh row and a fresh clock — which is correct, because
        # a fact still being observed is a fact still true.
        counts["copilot_memories"], deferred = await _sweep_in_batches(
            session, _COPILOT_MEMORY_SQL, {"cutoff": cutoff}
        )
        counts["deferred"] += int(deferred)
        # Pip's answer scores and thumbs (D-937) share the assistant's clock: they say
        # how its answers went, and outlive nothing else Pip keeps about this account.
        counts["copilot_outcomes"], deferred = await _sweep_in_batches(
            session, _COPILOT_OUTCOME_SQL, {"cutoff": cutoff}
        )
        counts["deferred"] += int(deferred)
        return counts

    if category == "kb":
        # `action` is not read here either, for `_SUMMARY_SQL`'s reason: a knowledge chunk
        # is free prose, so there is no shape to keep once the words are gone, and a
        # blanked row would still be a version the rollback screen offers.
        counts["kb_versions"], deferred = await _sweep_in_batches(
            session, _KB_EXPIRE_SQL, {"cutoff": cutoff}
        )
        counts["deferred"] += int(deferred)
        return counts

    if category == "transcript":
        if action == "delete":
            counts["transcripts"], deferred = await _sweep_in_batches(
                session, _TRANSCRIPT_DELETE_SQL, {"cutoff": cutoff}
            )
        else:
            counts["transcripts"], deferred = await _sweep_in_batches(
                session, _TRANSCRIPT_ANONYMIZE_SQL, {"cutoff": cutoff, "mark": REDACTED_MARK}
            )
        counts["deferred"] += int(deferred)
        counts["summaries"], deferred = await _sweep_in_batches(
            session, _SUMMARY_SQL, {"cutoff": cutoff}
        )
        counts["deferred"] += int(deferred)
        # Both gap tables, ALWAYS marked and never deleted, whatever the category's
        # action is. `delete` on this category means the turns themselves go; the gap
        # ROW is a count the client acts on, and destroying it would silently move their
        # analytics when a retention period elapsed. The words go either way.
        occurrences, deferred = await _sweep_in_batches(
            session, _GAP_QUOTE_SQL, {"cutoff": cutoff, "mark": REDACTED_MARK}
        )
        counts["deferred"] += int(deferred)
        examples, deferred = await _sweep_in_batches(
            session, _GAP_EXAMPLE_SQL, {"cutoff": cutoff, "mark": REDACTED_MARK}
        )
        counts["deferred"] += int(deferred)
        counts["knowledge_gap_quotes"] = occurrences + examples
        # THE VECTOR AND THE LEXEMES, on the same clock as the words they were built from
        # (D-503, `DERIVED_COPIES`). ALWAYS scrubbed and never deleted, whatever the
        # category's action is — for the gap tables' reason plus one this store has of its
        # own: the ingestion sweep DISCOVERS un-projected subjects, so a deleted row would
        # be re-projected on the next tick and a vector re-bought for text this arm had just
        # forgotten. The tombstone is what makes the forgetting durable.
        counts["caller_vectors"], deferred = await _sweep_in_batches(
            session, EXPIRE_CHUNKS_SQL, {"cutoff": cutoff, "category": category}
        )
        counts["deferred"] += int(deferred)
        # THE COPILOT CONVERSATION, on this same clock (D-540) — the founder's "the same
        # clock as call transcripts", taken literally rather than approximated with a new
        # category. See `_COPILOT_TURN_SQL`: this is the backstop behind the session-run
        # clearing, and it is here so a client's published transcript period is true of
        # every transcript we hold, including the one their staff typed.
        counts["copilot_turns"], deferred = await _sweep_in_batches(
            session, _COPILOT_TURN_SQL, {"cutoff": cutoff}
        )
        counts["deferred"] += int(deferred)
        # THE HANDOVER BRIEF (`DERIVED_COPIES`). ALWAYS cleared and never deleted,
        # whatever the category's action is, for the gap tables' reason: the row is the
        # client's record that a handover happened and how it ended, and destroying it
        # would silently move their own operational history when a retention period
        # elapsed. The words go either way.
        counts["handoff_briefs"], deferred = await _sweep_in_batches(
            session, _HANDOFF_BRIEF_SQL, {"cutoff": cutoff}
        )
        counts["deferred"] += int(deferred)
        # THE PROMISED CALL-BACK (`DERIVED_COPIES`). ALWAYS anonymized and never deleted,
        # whatever the category's action is, for the gap tables' reason: the row is the
        # client's record that a call-back was promised and how it ended, and destroying it
        # would silently move their own operational history when a period elapsed. The
        # number and the note go either way.
        counts["scheduled_callbacks"], deferred = await _sweep_in_batches(
            session,
            _CALLBACK_EXPIRE_SQL,
            {"cutoff": cutoff, "anon": ANONYMIZED_PHONE[:9], "reason": CALLBACK_EXPIRED_REASON},
        )
        counts["deferred"] += int(deferred)
        return counts

    if category == MEMORY_RETENTION_CATEGORY:
        # ITS OWN CLOCK SINCE D-507, and this used to be two statements tacked onto the
        # transcript arm above. The category exists because the question "how long may we
        # remember a caller between calls" has a different answer from "how long may we
        # keep what they said on one call" — 180 days and `delete`, `copilot_memory`'s
        # pair, against the transcript's tenant-set 365.
        #
        # BOTH HALVES OR NEITHER. `caller_memories.fact` is the sentence and the
        # `caller_chunks` rows of this kind are the vector and the lexemes built from it,
        # and an arm that expired one would leave the other as the sentence on file in the
        # form nobody looks at (D-503's premise: an embedding IS a copy).
        counts["caller_vectors"], deferred = await _sweep_in_batches(
            session, EXPIRE_CHUNKS_SQL, {"cutoff": cutoff, "category": category}
        )
        counts["deferred"] += int(deferred)
        counts["caller_memories"], deferred = await _sweep_in_batches(
            session, EXPIRE_MEMORIES_SQL, {"cutoff": cutoff}
        )
        counts["deferred"] += int(deferred)
        return counts

    if category == "lead":
        counts["leads"], deferred = await _sweep_in_batches(
            session, _LEAD_SQL, {"cutoff": cutoff, "anon": ANONYMIZED_PHONE[:9]}
        )
        counts["deferred"] += int(deferred)
        counts["lead_notes"], deferred = await _sweep_in_batches(
            session, _LEAD_NOTE_SQL, {"anon": ANONYMIZED_PHONE[:9]}
        )
        counts["deferred"] += int(deferred)
        counts["extractions"], deferred = await _sweep_in_batches(
            session, _EXTRACTION_SQL, {"cutoff": cutoff}
        )
        counts["deferred"] += int(deferred)
        counts["delivery_bodies"], deferred = await _sweep_objects_in_batches(
            session,
            select_sql=_DELIVERY_BODY_SELECT_SQL,
            finish_sql=_DELIVERY_BODY_CLEAR_SQL,
            params={"cutoff": cutoff},
            deferred_event="delivery_body_expiry_deferred",
        )
        counts["deferred"] += int(deferred)
        # The lead scope's projection, on the CRM clock (D-503). One statement, one
        # definition of "forget a caller chunk", shared with the transcript arm above and
        # with both erasure paths — `caller_erasure.py` owns it.
        counts["caller_vectors"], deferred = await _sweep_in_batches(
            session, EXPIRE_CHUNKS_SQL, {"cutoff": cutoff, "category": category}
        )
        counts["deferred"] += int(deferred)
        # THE UPLOADED CONTACT LIST on the same clock (`DERIVED_COPIES`), and the last
        # store in this schema that ageing could not reach. Anonymized and never deleted,
        # for `_LEAD_SQL`'s reason: a running campaign counts its own rows.
        counts["campaign_contacts"], deferred = await _sweep_in_batches(
            session, _CAMPAIGN_CONTACT_EXPIRE_SQL, {"cutoff": cutoff, "anon": ANONYMIZED_PHONE[:9]}
        )
        counts["deferred"] += int(deferred)
        counts["follow_up_runs"], deferred = await _sweep_in_batches(
            session, _FOLLOW_UP_RUN_EXPIRE_SQL, {"cutoff": cutoff, "anon": ANONYMIZED_PHONE[:9]}
        )
        counts["deferred"] += int(deferred)
        return counts

    return counts


async def _erase_delivery_bodies(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    subjects: Iterable[tuple[str, str]],
) -> int:
    """Destroy every retained webhook body belonging to these subjects. Returns the count.

    THE OBJECT STORE IS THE AUTHORITY HERE, not `webhook_deliveries.payload_ref`, and the
    difference matters exactly once: the delivery worker writes the object BEFORE it
    records the reference, so a worker that died in between left an object with no row
    pointing at it. A DB-driven erasure would walk straight past that object — and an
    object holding a data principal's name and number that no erasure can reach is the
    breach this whole design exists to avoid. Listing by the key's subject prefix finds
    it, because the subject is IN the key (`storage.delivery_body_key`).

    RAISES `StorageUnavailableError` (an `arq.Retry`) when the store will not answer.
    That aborts the erasure and rolls the transaction back, so `completed_at` stays NULL
    and the idempotency guard lets the retry redo the whole thing. The alternative —
    proceed and note it — writes a certificate that says "erased" over a copy we did not
    look for, and a proof that overclaims is worse than one that has not been issued yet.
    """
    # A tenant with no outbound endpoint has never had a delivered body, so there is
    # nothing to enumerate. Asked FIRST, and not as an optimisation: without it every
    # erasure on the platform — including the overwhelming majority, for clients who have
    # configured no CRM sync at all — would depend on the object store being up, and a
    # storage outage would stop DPDP erasures that have nothing to do with storage.
    #
    # Sound in both directions. A body is only ever written by the delivery worker, which
    # loads an endpoint row first; and endpoints are DEACTIVATED, never deleted
    # (`integrations/routes.deactivate_endpoint` keeps the row precisely so the delivery
    # history stays readable), so "had a delivery once" implies "has a row now".
    has_endpoint = (await session.execute(text("SELECT 1 FROM outbound_webhooks LIMIT 1"))).first()
    if has_endpoint is None:
        return 0

    keys: list[str] = []
    for subject_type, subject_id in subjects:
        keys += await storage.keys_under(
            storage.delivery_body_subject_prefix(
                tenant_id=tenant_id, subject_type=subject_type, subject_id=subject_id
            )
        )
    if not keys:
        return 0
    await storage.delete_objects(keys)
    # The reference goes in the same transaction as the rest of the erasure. Scoped
    # through `outbound_webhooks` because this table has no RLS policy — the same reason
    # every other query against it in this codebase carries that subquery.
    await session.execute(
        text(
            "UPDATE webhook_deliveries SET payload_ref = NULL WHERE payload_ref = ANY(:keys) "
            "AND endpoint_id IN (SELECT id FROM outbound_webhooks)"
        ),
        {"keys": keys},
    )
    return len(keys)


async def _erase_engine_payloads(
    session: AsyncSession, *, tenant_id: UUID, call_ids: Sequence[UUID]
) -> int:
    """Destroy every archived RAW vendor payload for these calls. Returns the count.

    The archive (`storage.archive_payload`) keeps the engine's own webhook/poll document
    for a call, and that document carries the caller's number and the transcript — so it
    is personal data with an erasure duty, not an inert debug artifact, and D-126 gave its
    key a `{tenant}/{call}` prefix precisely so this arm could exist. It is written the
    same shape as `_erase_delivery_bodies` and for the same three reasons:

    * **The DELETE is driven by the object store, not by the column.** One call can hold
      several archived documents — the engine fires a payload per status transition — and
      `engine_payload_ref` holds one key. Listing the call's prefix destroys all of them,
      including any sibling no column ever named.
    * **A refusal to answer RAISES** (`StorageUnavailableError` is an `arq.Retry`), which
      rolls the erasure back and leaves `completed_at` NULL for the retry. A certificate
      that claims a destruction we did not attempt is the one failure worse than a late
      certificate.
    * **The reference is cleared in the same transaction as the delete**, so no cleared
      pointer ever outlives a surviving object and no surviving pointer names a deleted
      one.

    WHY THE COLUMN GATES THE LISTING, when `_erase_delivery_bodies`' equivalent gate is a
    table probe. Without a gate every DPDP erasure on the platform would depend on the
    object store being up — a storage outage would stop erasures that have nothing to do
    with storage — which is the argument that path already makes and this one does not get
    to ignore. The gate is a PK lookup over the calls being erased, and it is sound in both
    directions because `archive_payload` states the write order it requires: the reference
    is committed BEFORE the object is PUT. A reference naming an object that does not exist
    is harmless (deleting an absent key is a no-op); an object no reference names would be
    unreachable, which is the defect this whole change exists to remove. Once any of these
    calls carries a reference the listing runs over ALL of them, so a sibling that lost its
    own reference is still destroyed.

    THE PRODUCER NOW EXISTS, and this arm is no longer guarding an empty store: D-126 built
    it BEFORE the producer because after the producer the unreachable objects already do,
    and `pipeline._archive_engine_document` is that producer. It commits
    `engine_payload_ref` before the PUT, which is exactly what keeps the gate above sound.
    """
    if not call_ids:
        return 0
    # The gate. `id = ANY(...)` is the primary key, so this is an index probe over the
    # calls in hand rather than a scan of a column with one writer.
    archived = (
        await session.execute(
            text(
                "SELECT 1 FROM calls WHERE id = ANY(:ids) AND engine_payload_ref IS NOT NULL "
                "LIMIT 1"
            ),
            {"ids": list(call_ids)},
        )
    ).first()
    if archived is None:
        return 0

    keys: list[str] = []
    for call_id in call_ids:
        keys += await storage.keys_under(
            storage.payload_call_prefix(tenant_id=tenant_id, call_id=call_id)
        )
    if not keys:
        return 0
    await storage.delete_objects(keys)
    # RLS scopes this to the tenant; `calls` is not an append-only table (hard rule 4's
    # registry names neither it nor any object-ref column), so clearing the ref is a
    # plain UPDATE rather than a compensating entry.
    await session.execute(
        text(
            "UPDATE calls SET engine_payload_ref = NULL, updated_at = now() "
            "WHERE id = ANY(:ids) AND engine_payload_ref IS NOT NULL"
        ),
        {"ids": list(call_ids)},
    )
    return len(keys)


# The recordings this erasure reached, split by whether destroying them is lawful TODAY.
# Read BEFORE the pointer clear — afterwards the question is unanswerable, which is how
# the whole collision stayed invisible.
# BOTH RECORDINGS, for `_RECORDING_SELECT_SQL`'s reason and one that matters more here: an
# erasure that reached the AI half of a call and left the transferred leg behind would issue
# a certificate saying the recording was destroyed while a recording of the same person,
# talking to a member of the client's staff, sat in the bucket. `unnest` rather than two
# columns because the caller's loop is per OBJECT — a hold row is per object, and always
# was (`recording_erasure_holds` is unique on `(tenant_id, object_key)`), so emitting one
# row per key is what makes the widening a no-op downstream instead of a second branch.
_ERASURE_RECORDINGS_SQL = f"""
SELECT c.id, k.object_key,
       {_CLOCK} + make_interval(days => :floor) AS lawful_at
FROM calls c
CROSS JOIN LATERAL unnest(ARRAY[c.recording_url, c.transfer_recording_url]) AS k(object_key)
WHERE c.id = ANY(:ids) AND k.object_key IS NOT NULL
"""

#: Calls of our own loop whose audio no pointer names (D-1097). The loop puts it at the call's
#: fixed key before it reports, so one still being settled, or whose report was lost, may have
#: audio `calls.recording_url` does not say. One already scheduled is not asked about again.
_UNPOINTED_RECORDINGS_SQL = f"""
SELECT c.id, v.settled_at IS NULL, {_CLOCK} + make_interval(days => :floor) AS lawful_at
FROM calls c JOIN voice_calls v ON v.id = c.id
WHERE c.id = ANY(:ids) AND c.recording_url IS NULL AND v.opened_at IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM recording_erasure_holds h WHERE h.call_id = c.id)
"""

# `ON CONFLICT DO NOTHING` on the (tenant_id, object_key) unique: a retried erasure — the
# storage outage below rolls the whole transaction back and arq runs it again — must
# re-record the same hold without failing on its own previous attempt. Nothing about a
# hold changes between attempts, so DO NOTHING is the correct resolution rather than an
# upsert that would move `erase_after` on every retry.
# EXACTLY ONE OWNER, and the database says so (`ck_recording_hold_one_owner`, migration
# f3a71c9e26b4). A hold is an obligation one erasure incurred, and there are two kinds of
# erasure now — one data principal's §12 request (`deletion_requests`) and the end of an
# engagement (`tenant_erasure_requests`). Both must be able to schedule a destruction,
# and a destruction must name the certificate that promised it, so the arc is exclusive
# rather than one nullable column reused for two meanings.
_HOLD_INSERT_SQL = """
INSERT INTO recording_erasure_holds
  (id, tenant_id, call_id, request_id, tenant_erasure_id, object_key, erase_after,
   created_at)
VALUES (:id, :tid, :cid, :rid, :teid, :key, :erase_after, now())
ON CONFLICT (tenant_id, object_key) DO NOTHING
"""


async def _erase_recordings(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    call_ids: list[UUID],
    hold_deletion_request_id: UUID | None = None,
    hold_tenant_erasure_id: UUID | None = None,
) -> tuple[int, int, datetime | None]:
    """Destroy the audio this erasure may destroy; SCHEDULE the audio it may not yet.

    Returns `(within_floor, destroyed, latest_scheduled_destruction)`.

    THE TENSION, AND THE DECISION THIS FUNCTION CARRIES OUT. For a recording younger than
    the retention floor, §4's erasure duty and §1's floor point opposite ways; the founder
    decided (D-810, SEC-COMP §4) that the floor holds. This function never destroys a
    recording inside the floor, and it does not make the POINTER clear conditional on age —
    the caller still nulls `recording_url` for every matched call.

    **A CALL MAY HAVE TWO RECORDINGS AND THIS FUNCTION NEVER HAD TO LEARN THAT** (D-533):
    the SELECT emits one row per OBJECT, the loop below was already per object, and a hold
    row was already per object. Both legs of a handed-over call are therefore judged
    against the same floor, destroyed in the same statement or deferred to the same
    schedule, and counted in the same return — which is what makes the certificate's
    numbers describe the audio rather than the calls.

    What it settles is the part that was never a question: a recording PAST the floor.
    There is no rule requiring its retention, DPDP §12(3) obliges erasure "unless
    retention of the same is necessary for the specified purpose or for compliance with
    any law for the time being in force", and no such law reaches it — so the bytes go
    now. And for a recording inside the floor, the lawful basis for keeping it is
    TIME-LIMITED; DPDP §8(7)'s storage limitation makes holding it past that point a
    breach on its own. A deferral is therefore a SCHEDULE, and the hold row is the handle
    the sweep needs to keep it. Before this function existed the pointer clear destroyed
    that handle, so an erasure request made the audio permanently undeletable — which is
    not either side of the decision, it is the failure to have one.

    Storage refusing to answer RAISES (`StorageUnavailableError` is an `arq.Retry`), which
    rolls the transaction back and leaves `completed_at` NULL for the retry. Same contract
    as `_erase_delivery_bodies` and for the same reason: a certificate claiming a
    destruction we did not perform is worse than one not yet issued.
    """
    # Mirrors `ck_recording_hold_one_owner`. The database is the authority; this is here
    # so a caller that gets it wrong is told which call site is wrong, rather than
    # discovering it as a CheckViolation from an INSERT several frames down.
    if (hold_deletion_request_id is None) == (hold_tenant_erasure_id is None):
        raise ValueError("a recording hold needs exactly one owning erasure request")

    rows = (
        await session.execute(
            text(_ERASURE_RECORDINGS_SQL),
            {"ids": call_ids, "floor": RECORDING_FLOOR_DAYS},
        )
    ).all()
    unpointed = await session.execute(
        text(_UNPOINTED_RECORDINGS_SQL), {"ids": call_ids, "floor": RECORDING_FLOOR_DAYS}
    )
    found = [(row[0], row[1], row[2]) for row in rows]
    for call_id, unsettled, lawful_at in unpointed.all():
        key = storage.recording_key(tenant_id, UUID(str(call_id)))
        # An unsettled call's audio may land after this, so its destruction is scheduled unseen.
        if unsettled or await storage.object_exists(key):
            found.append((call_id, key, lawful_at))
    if not found:
        return 0, 0, None

    now = datetime.now(UTC)
    destroy_now: list[str] = []
    defer: list[tuple[UUID, str, datetime]] = []
    for call_id, key, lawful_at in found:
        if lawful_at <= now:
            destroy_now.append(str(key))
        else:
            defer.append((UUID(str(call_id)), str(key), lawful_at))

    if destroy_now:
        await storage.delete_objects(destroy_now)
    for call_id, key, lawful_at in defer:
        await session.execute(
            text(_HOLD_INSERT_SQL),
            {
                "id": uuid7(),
                "tid": tenant_id,
                "cid": call_id,
                "rid": hold_deletion_request_id,
                "teid": hold_tenant_erasure_id,
                "key": key,
                "erase_after": lawful_at,
            },
        )
    latest = max((lawful_at for _, _, lawful_at in defer), default=None)
    return len(defer), len(destroy_now), latest


#: The campaign contact row, erased in place. Never a DELETE, for `_LEAD_SQL`'s reason
#: turned around: `campaign_contacts` is referenced by nothing, but a running campaign
#: counts its own rows to decide when it is finished, and removing them mid-flight would
#: make a campaign that has dialled 400 of 500 people report a total of 100.
#:
#: **`status = 'dnc_blocked'` IS THE LOAD-BEARING PART.** Anonymizing the number alone
#: would leave the row `pending` with a live campaign behind it, and the dispatcher reads
#: `status`, not the number — so the erasure would have been followed by a dial. That is
#: the second consequence P3.1 names and the one that is not merely a records gap: **we
#: would ring a person whose certificate says they were removed.** `dnc_blocked` is
#: already the status the compliance gate's own refusal writes, so a settled campaign
#: reports this row exactly as it reports one the DNC list stopped, and no reader needs a
#: new state.
#:
#: **`dedupe_hash` WAS CLEARED HERE TOO, and it was not in the finding.** It held
#: `sha256(phone)[:16]` — unsalted, and Indian mobile E.164 is a ~10^9 space anyone can
#: enumerate in seconds, so leaving it was leaving the number in a form that reverses. It
#: was only a dedupe key within one upload and nothing read it after the import, so the
#: column was DROPPED (`a3f7d21c8b45`) rather than blanked on every sweep for ever. There
#: is no arm for it below because there is no column.
#:
#: `custom` is the whole of what the client pasted from their CSV beside the phone and
#: the name — every other column, whatever it was — so it is emptied rather than
#: inspected. We do not know what is in it, which is precisely why it cannot stay.
_CAMPAIGN_CONTACT_ERASE_SQL = """
UPDATE campaign_contacts
SET phone_e164 = :anon || right(replace(id::text, '-', ''), 12),
    name = NULL,
    custom = NULL,
    status = 'dnc_blocked',
    next_attempt_at = NULL,
    updated_at = now()
WHERE {predicate}
  AND left(phone_e164, length(:anon)) <> :anon
"""


async def _erase_campaign_contacts(session: AsyncSession, *, phone: str | None = None) -> int:
    """Erase this subject's uploaded contact rows — or every one in the tenant.

    ONE STATEMENT, TWO CALLERS, because the alternative is two statements that drift and
    a certificate that is right about one erasure and wrong about the other. `phone=None`
    is the tenant-wide arm; a number is the per-subject arm.

    THE GAP THIS CLOSES (P3.1). The string `campaign_contacts` appeared in NEITHER erasure
    path, and the table carries `phone_e164 NOT NULL`, `name`, and a `custom` JSONB
    holding every other column the client pasted from their CSV. So a data principal who
    exercised DPDP §12 got a certificate saying their record was removed while their
    number, their name and their pasted details sat in a campaign list — and the row was
    still `pending`, so the next dispatch tick would have called them.

    THE ANONYMIZED PREFIX IS THE ALREADY-DONE GUARD, exactly as in `_LEAD_SQL`, and for
    the same reason: keying on `name IS NOT NULL` would skip every row whose upload
    carried no name, which are the rows that consist of nothing but a phone number.

    THE PER-ROW SUFFIX KEEPS `uq_campaign_contacts_campaign_id_phone_e164` SATISFIABLE —
    two erased contacts in one campaign would otherwise collide on a constant and abort the
    whole erasure.

    ⚠ IT WAS `substr(id::text, 1, 8)` AND THAT DID NOT WORK, which a UNIQUE VIOLATION from
    `tests/retention_uploaded_and_promised_test.py` found: these ids are UUIDv7
    (`db/base.uuid7`), whose first 32 bits are the top of a 48-bit millisecond timestamp —
    so the leading eight hex characters are a ~65-SECOND BUCKET, identical for every row
    created in the same minute. Two contacts uploaded in one CSV therefore anonymized to
    the same string, the unique index refused it, and the erasure aborted with nothing
    written and no certificate. The TAIL is the random half of a v7 (48 bits taken here),
    which is what the sibling statement below and this one now share.
    """
    predicate = "TRUE" if phone is None else "phone_e164 = :phone"
    params: dict[str, Any] = {"anon": ANONYMIZED_PHONE[:9]}
    if phone is not None:
        params["phone"] = phone
    result = await session.execute(
        text(_CAMPAIGN_CONTACT_ERASE_SQL.format(predicate=predicate)), params
    )
    return int(rowcount_of(result) or 0)


#: THE PROMISED CALL-BACK, WHICH IS `campaign_contacts`' GAP ONE TABLE ALONG (D-514).
#:
#: `scheduled_callbacks` holds `phone_e164 NOT NULL` and a model-written `note` about what
#: the caller wanted, and the row deliberately OUTLIVES the call it was made on — so a DPDP
#: erasure that scrubs `calls` and `leads` reaches none of it. Both consequences of P3.1
#: apply here word for word, and the second is the sharp one: a `scheduled` row is claimed
#: by the dispatch tick from its own instant onward, so **we would telephone a person whose
#: certificate says they were removed.**
#:
#: `status = 'cancelled'` IS THE LOAD-BEARING PART, exactly as `dnc_blocked` is over there.
#: Anonymizing the number alone leaves a claimable row behind, and the claim reads `status`
#: and `requested_at`, never the number. `cancelled` is already what the client's own
#: "call it off" button writes, so a settled promise reports identically and no reader needs
#: a new state. It is applied ONLY to rows that have not settled — a `completed` call-back
#: is a record of a call that happened and rewriting its ending would make the erasure lie
#: about the past to protect the future.
#:
#: **`dialing` IS CANCELLED HERE AND IS NOT ELSEWHERE**, which is the one place this arm
#: departs from `callbacks.service.cancel_for_phones`. That function leaves a `dialing` row
#: alone because telling a CLIENT a call was called off while the phone rings would be a
#: lie. An erasure is not a client's cancel button: the row must stop being claimable and
#: must stop holding the number, and `settle_dialled` reads `last_call_id` rather than the
#: status, so the in-flight dial still resolves.
#:
#: `note` is emptied rather than inspected. It is a model's summary of what a person said
#: on a phone call, which is precisely the class of text an erasure exists to remove.
_CALLBACK_ERASE_SQL = """
UPDATE scheduled_callbacks
SET phone_e164 = :anon || right(replace(id::text, '-', ''), 12),
    note = NULL,
    status = CASE WHEN settled_at IS NULL THEN 'cancelled' ELSE status END,
    settled_at = coalesce(settled_at, now()),
    last_refusal_reason = coalesce(last_refusal_reason, :reason),
    next_attempt_at = NULL,
    updated_at = now()
WHERE {predicate}
  AND left(phone_e164, length(:anon)) <> :anon
RETURNING id, status
"""

#: What a client reads on a call-back an erasure stopped. It says what happened without
#: naming the person, because the row it sits on no longer names them either.
CALLBACK_ERASED_REASON = (
    "This person asked us to delete their information, so we did not ring them back."
)


async def _erase_scheduled_callbacks(session: AsyncSession, *, phone: str | None = None) -> int:
    """Stop and forget this subject's promised call-backs — or every one in the tenant.

    ONE STATEMENT, TWO CALLERS, for `_erase_campaign_contacts`' reason directly above: two
    statements drift, and a certificate that is right about one erasure and wrong about the
    other is worse than one that is wrong about both, because nobody re-reads it.

    KEYED ON THE NUMBER and on nothing else. A call-back has no lead to be found by (the
    extraction has not run when it is booked) and its `source_call_id` is nullable
    provenance — that is the whole shape of the table, and it is why this arm exists rather
    than falling out of the `calls` scrub.

    THE ANONYMIZED PREFIX IS THE ALREADY-DONE GUARD, and the per-row suffix is what keeps
    two erased promises in one tenant distinguishable — there is no unique index on the
    number here, but the two statements are read side by side and a constant in one of them
    would invite a constant in the other. It is the UUID's RANDOM TAIL rather than its head
    for the reason `_erase_campaign_contacts` records: a v7's leading hex characters are a
    ~65-second timestamp bucket, which over there was a unique violation that aborted the
    erasure and here would silently give two people the same anonymized number.
    """
    predicate = "TRUE" if phone is None else "phone_e164 = :phone"
    params: dict[str, Any] = {
        "anon": ANONYMIZED_PHONE[:9],
        "reason": CALLBACK_ERASED_REASON,
    }
    if phone is not None:
        params["phone"] = phone
    rows = (
        await session.execute(text(_CALLBACK_ERASE_SQL.format(predicate=predicate)), params)
    ).all()
    # The calls they were promised on stop saying one is booked.
    await on_call.restate(session, [row[0] for row in rows if row[1] == "cancelled"])
    return len(rows)


_FOLLOW_UP_RUN_ERASE_SQL = """
UPDATE follow_up_runs
SET phone_e164 = :anon || right(replace(id::text, '-', ''), 12),
    status = CASE WHEN status IN ('running', 'waiting') THEN 'stopped' ELSE status END,
    end_reason = CASE WHEN status IN ('running', 'waiting') THEN 'lead_erased' ELSE end_reason END,
    ended_at = coalesce(ended_at, now()),
    wake_at = NULL,
    waiting_call_id = NULL,
    updated_at = now()
WHERE {predicate}
  AND left(phone_e164, length(:anon)) <> :anon
"""


async def _erase_follow_up_runs(session: AsyncSession, *, phone: str | None = None) -> int:
    """Stop and forget this subject's Follow-up runs, or every one in the tenant (D-940).

    `_erase_scheduled_callbacks`' shape and reason: keyed on the number, one statement for
    both erasures, the anonymized prefix as the already-done guard and the id's random tail
    as the per-row suffix. A run's events hold ids and short codes only, so they stay.
    """
    predicate = "TRUE" if phone is None else "phone_e164 = :phone"
    params: dict[str, Any] = {"anon": ANONYMIZED_PHONE[:9]}
    if phone is not None:
        params["phone"] = phone
    result = await session.execute(
        text(_FOLLOW_UP_RUN_ERASE_SQL.format(predicate=predicate)), params
    )
    return int(rowcount_of(result) or 0)


# THE KNOWLEDGE-BASE SEARCH — what an erasure can honestly do about a client's own
# uploaded content, and what it must not do (D-179, LEGAL-SURFACE F-3).
#
# The register used to tell a data principal the knowledge base was "not searched". That
# was true and it was the wrong true thing: a client's FAQ can contain a caller's callback
# number — the AUP now forbids putting personal data there, which is a term, not a
# mechanism — and "we did not look" is not an answer a Fiduciary can give when looking is
# one query.
#
# So the erasure LOOKS and REPORTS, and does not delete. Three reasons it stops there:
#
#   * The content is the CLIENT'S OWN, written by them for their agent to quote. Deleting
#     a paragraph out of a live price list because a phone number appears in it would
#     silently change what the agent says on the next call, and we cannot tell a callback
#     number from the shop's own landline.
#   * The engine holds a copy of the live version. Editing ours without theirs would make
#     the two disagree, which is the divergence the reconciliation sweep (D-158) exists to
#     catch — the erasure would be manufacturing the incident.
#   * A count is what makes the manual step ACTIONABLE. "Two of your knowledge documents
#     mention this number" is a task; "the knowledge base was not searched" is a shrug.
#
# `strpos` rather than `LIKE '%'||…||'%'`: the number is a substring, not a pattern, so
# there is nothing for a wildcard to add — and a literal `%` inside a `text()` statement
# is a paramstyle hazard this file has no other example of and does not need a first one.
#
# THE MATCH IS ON DIGITS, not on the E.164 string. A client pastes "call 98765 43210" or
# "+91-98765-43210" — never the form the CRM holds — so a `LIKE '%+919876543210%'` would
# report zero on exactly the documents this exists to find. Both sides are stripped to
# digits and the subscriber number (the last ten) is what is compared: enough to be
# specific in the Indian mobile space, and forgiving of every separator. It over-matches
# rather than under-matches by design — a false positive costs a human one look at a
# document, a false negative costs a person their erasure.
_KB_SUBJECT_MATCH_SQL = """
SELECT count(*) FROM kb_documents
WHERE strpos(regexp_replace(content, '[^0-9]', '', 'g'), :digits) > 0
"""


# HOW AN ERASURE ARM WITH NO INDEX BEHIND IT IS RUN, AND WHY IT IS NOT ONE STATEMENT.
#
# Two of the subject arms below cannot use an index and never will: they compare the last
# ten DIGITS of a number against `regexp_replace(<column>, '[^0-9]', '', 'g')`, which is a
# per-row function call over a whole table. That is the right predicate — see
# `_KB_SUBJECT_MATCH_SQL` for why the match is on digits rather than on the E.164 string —
# but as a SINGLE statement it is a sequential scan with no LIMIT, so one erasure request
# on a large tenant is a multi-minute statement holding locks the whole time.
#
# THE FIX IS NOT A LONGER TIMEOUT, and the distinction matters because a `statement_timeout`
# is arriving on this deployment. A timeout CANCELS the statement: the erasure raises, the
# transaction rolls back, and a §12 request that must complete instead fails on a tenant
# for being large. An override exempting the erasure job from the timeout would keep it
# working and would also keep the lock, which is the actual defect — the timeout is a
# symptom detector, not the disease.
#
# So each arm becomes a series of BOUNDED statements. Every one is small enough to finish
# far inside any timeout worth setting, and none of them holds a lock for longer than it
# takes to delete 500 rows. The loop terminates without a cursor for `_TENANT_LEAD_PAGE_SQL`'s
# reason: these are DELETEs, so the rows the statement removed cannot match the next one.
#
# AND THERE IS NO ROW BUDGET, unlike the retention sweep's `TENANT_ROW_BUDGET`. The sweep
# may legitimately defer work to the next tick — a TTL that slides by an hour is nothing.
# An erasure may not: what it does not reach, the certificate says it did. So this loop
# runs until the predicate is empty, and the bound it respects is the STATEMENT's, not the
# request's.
async def _delete_in_batches(session: AsyncSession, sql: str, params: dict[str, Any]) -> int:
    """Run one erasure DELETE as a series of bounded statements. Returns the total.

    `sql` must carry a `:batch` limit and must be a DELETE whose own effect makes its rows
    stop matching, which is what makes the loop terminate and what makes it safe to run
    with no cursor.
    """
    erased = 0
    for _ in range(_MAX_ERASURE_BATCHES):
        result = await session.execute(text(sql), {**params, "batch": SUBJECT_ERASURE_BATCH})
        removed = int(rowcount_of(result) or 0)
        erased += removed
        if removed < SUBJECT_ERASURE_BATCH:
            return erased
    raise RuntimeError(
        f"erasure batch loop did not converge after {_MAX_ERASURE_BATCHES} statements "
        f"({erased} rows removed); the predicate is not making progress and no "
        "certificate may be written from a partial erasure"
    )


# THE COPILOT CONVERSATION, REACHED BY THE NUMBER (D-540).
#
# THIS ARM IS HOW A STORED NUMBER IS FOUND. Since D-788 a turn is stored as said once the
# account turned Pip on (`copilot/transcript.py`), so a question that names a caller's
# number keeps it until the conversation ends; a §12 request arriving first reaches it
# here.
#
# A DELETE WHERE `_KB_SUBJECT_MATCH_SQL` ONLY COUNTS, and the difference is whose text it
# is. A knowledge document is the CLIENT'S OWN business content — a price list that
# happens to name a number — and destroying it would take away something they wrote and
# still need. A chat turn quoting a caller has no second purpose: if it names the person
# who asked to be forgotten, forgetting it is the whole obligation.
#
# Digits-only comparison on the last ten, `_KB_SUBJECT_MATCH_SQL`'s matcher verbatim, so
# `+91 98765 43210`, `09876543210` and `9876543210` are one number. It over-matches rather
# than under-matches by design: a false positive costs one console turn nobody will miss,
# a false negative costs a person their erasure.
#
# ⚠ **WHAT IT CANNOT REACH IS A NAME**, and `copilot/transcript.py` records the same
# limit. This request is keyed on a phone number; `redact()` recognises identifiers and
# not proper nouns, so "what did Lakshmi's enquiry say" is unreachable by any predicate
# here. Three things do reach it — the conversation ending with its owner's last session,
# the `transcript` retention clock, and tenant offboarding, which deletes every row.
#
# ⚠ **THE CERTIFICATE NOW SAYS SO, IN TWO ENTRIES, AND THIS COMMENT USED TO SAY IT DID
# NOT.** `compliance/deletion.ERASURE_LIMITATIONS` carries the assistant-specific entry
# (keyword `assistant`, covering these turns and `copilot_memories`, which has had the
# identical limit since D-484) and, beside it, the GENERAL one this arm is an instance of:
# the erasure is keyed on a number, so no predicate it has can reach a record that named
# the person by NAME. The general entry exists because the limit is not the assistant's —
# it is every digit-keyed arm's, this one and `_OUTBOX_SUBJECT_SQL` and
# `_KB_SUBJECT_MATCH_SQL` alike — and `tests/dpdp_known_gaps_test.py` holds the OPEN defect
# with a probe that turns red the day the keying stops being digits.
#
# BATCHED (`_delete_in_batches`), because this predicate can use no index: read that
# function for why the answer is a series of bounded statements and not a longer timeout.
_COPILOT_TURN_SUBJECT_SQL = """
DELETE FROM copilot_conversation_turns WHERE id IN (
  SELECT id FROM copilot_conversation_turns
  WHERE strpos(regexp_replace(content, '[^0-9]', '', 'g'), :digits) > 0
  LIMIT :batch)
"""


async def _erase_copilot_turns(session: AsyncSession, *, phone: str) -> int:
    """Delete every stored copilot turn that names this number. Returns the row count.

    RLS scopes it to the tenant (hard rule 1). Nothing but the count leaves — no turn id,
    no user id and certainly no text, because this travels into a proof that is filed and
    forwarded, and hard rule 6 does not stop being true inside a compliance artefact.
    """
    digits = "".join(character for character in phone if character.isdigit())[-10:]
    if not digits:
        return 0
    return await _delete_in_batches(session, _COPILOT_TURN_SUBJECT_SQL, {"digits": digits})


_COPILOT_MEMORY_SUBJECT_SQL = """
DELETE FROM copilot_memories WHERE id IN (
  SELECT id FROM copilot_memories
  WHERE strpos(regexp_replace(content, '[^0-9]', '', 'g'), :digits) > 0
  LIMIT :batch)
"""


async def _erase_copilot_memories(session: AsyncSession, *, phone: str) -> int:
    """Delete the assistant's distilled notes (`copilot_memories`) that carry this number's
    digits, as `_erase_copilot_turns` does for the conversation (D-893 F4). Notes are
    written through `memory.redacted_content`, so this is usually zero; it is the arm that
    makes a note which slipped past redaction erasable rather than a certificate gap. A
    note naming the person by NAME stays the published 'assistant' / 'by name' limitation
    (`compliance/deletion.py`), which deliberately does not erase by name. Only the count
    leaves."""
    digits = "".join(character for character in phone if character.isdigit())[-10:]
    if not digits:
        return 0
    return await _delete_in_batches(session, _COPILOT_MEMORY_SUBJECT_SQL, {"digits": digits})


# THE HANDOVER BRIEF, REACHED BY THE CALL (D-533).
#
# THE HOLE THIS CLOSES is `scrub_quotes_for_calls`' hole, one table along, and the same
# sentence answers the same objection. A DPDP erasure does not DELETE a call — it empties
# one — so the `ON DELETE SET NULL` on `handoff_attempts.source_call_id` never fires, and
# nothing else named this table: not `execute_deletion_request`, not `deletion_proof`, not
# the tenant-erasure register, and not one `retention_policies` category, so the row
# survived BOTH clocks. What it holds is a language model's prose about a live
# conversation — why this caller asked for a person, and what had been said so far —
# filed against `source_call_id` beside the number that rang.
#
# "IT IS REDACTED ON WRITE" IS NOT A DEFENCE, and `agents/handoff.redacted_brief` really does
# redact. `knowledge_gap_occurrences.question_redacted` is redacted on write too and is
# scrubbed by this erasure for the reason `scrub_quotes_for_calls` spells out: redaction
# removes IDENTIFIERS from a sentence and leaves the SENTENCE. "She wants a refund for the
# scan her husband had last month" survives it intact.
#
# CLEARED, NOT DELETED, exactly as the gap quotes are scrubbed rather than deleted: the
# row is the client's record that a handover happened, which of their staff took it, how
# long the leg ran and how it ended. None of that is the caller's data and all of it is
# the client's. The two prose columns are.
#
# MATCHED ON THE EXECUTION AS WELL AS ON THE CALL ID, which is a belt in
# `_erase_delivery_bodies`' shape and closes a real gap rather than decorating one:
# `source_call_id` is nullable and is back-filled only by `settle_handoff`, so a handover
# on a call this request DID find can still be joined to it by nothing but the execution
# id the two rows share (`handoff.py::_record` selects the call by the same
# `engine_call_id`). Missing that row would leave the brief as the last surviving account
# of the conversation, which is the defect this arm exists for.
_HANDOFF_BRIEF_ERASE_SQL = """
UPDATE handoff_attempts SET reason = NULL, summary = NULL, updated_at = now()
WHERE (
    source_call_id = ANY(:ids)
    OR source_execution_id IN (
      SELECT engine_call_id FROM calls WHERE id = ANY(:ids) AND engine_call_id IS NOT NULL)
  )
  AND (reason IS NOT NULL OR summary IS NOT NULL)
"""


_TEAM_ALERT_ERASE_SQL = """
UPDATE team_alerts SET reasons = '[]'::jsonb, updated_at = now()
WHERE call_id = ANY(:ids) AND reasons <> '[]'::jsonb
"""


async def _erase_team_alert_reasons(session: AsyncSession, *, call_ids: Sequence[UUID]) -> None:
    """Clear what each team alert (D-904) recorded about these calls: the matched answers are
    this caller's extraction values. The row stays as the record that the team was told; the
    address it went to is the business's own, not the caller's. The message itself was never
    stored (the agent's note rode in the outbox payload, cleared at publish)."""
    if call_ids:
        await session.execute(text(_TEAM_ALERT_ERASE_SQL), {"ids": list(call_ids)})


#: The owner alerts the gate recorded about these leads and calls (D-1048, D-1054). A phone
#: alert's title is the bell's sentence, which names the caller ("A call from <name>
#: failed"), and the email and WhatsApp rows carry the ids in `ref`. Every dedupe key names
#: the lead or call it is about (`phone:lead_hot:<lead>`, `hot-lead:<lead>:<call>`), so the
#: ids are the predicate, matched as text so a key shape added later is still found.
_NOTIFICATION_SUBJECT_MATCH = """
EXISTS (SELECT 1 FROM unnest(CAST(:ids AS text[])) AS i(id)
        WHERE strpos(d.dedupe_key, i.id) > 0
           OR strpos(COALESCE(d.href, ''), i.id) > 0
           OR strpos(COALESCE(d.ref::text, ''), i.id) > 0)
"""
#: One still waiting for quiet hours or the daily cap is deleted: `release_held_alerts`
#: would otherwise send the erased caller's name, or queue a WhatsApp alert for them, after
#: the certificate.
_NOTIFICATION_HELD_ERASE_SQL = f"""
DELETE FROM notification_deliveries d
WHERE d.state IN ('held', 'folded') AND {_NOTIFICATION_SUBJECT_MATCH}
"""
#: One already sent or released keeps its row, the gate's record that it went (and what
#: stops the same alert going twice); the sentence and the ids go.
_NOTIFICATION_SENT_ERASE_SQL = f"""
UPDATE notification_deliveries d
SET title = :mark, detail = NULL, href = NULL, ref = NULL, updated_at = now()
WHERE d.state IN ('sent', 'released') AND d.title IS DISTINCT FROM :mark
  AND {_NOTIFICATION_SUBJECT_MATCH}
"""


async def _erase_owner_alerts(
    session: AsyncSession, *, lead_ids: Sequence[UUID], call_ids: Sequence[UUID]
) -> int:
    """Remove these leads' and calls' owner alerts from the alert gate's record. Returns
    the row count."""
    ids = [str(i) for i in (*lead_ids, *call_ids)]
    if not ids:
        return 0
    held = await session.execute(text(_NOTIFICATION_HELD_ERASE_SQL), {"ids": ids})
    sent = await session.execute(
        text(_NOTIFICATION_SENT_ERASE_SQL), {"ids": ids, "mark": REDACTED_MARK}
    )
    return int(rowcount_of(held) or 0) + int(rowcount_of(sent) or 0)


#: Our own loop's record of a call (D-1097): who was on it, what the dial carried and the
#: loop's report, transcript included. The row stays as the call's times and cause until its
#: own clock (`workers/voice_calls`); the sealed halves are the person's.
_VOICE_CALL_ERASE_SQL = """
UPDATE voice_calls SET dial_sealed = NULL, report_sealed = NULL, updated_at = now()
WHERE id = ANY(:ids) AND (dial_sealed IS NOT NULL OR report_sealed IS NOT NULL)
"""


async def _erase_voice_calls(session: AsyncSession, *, call_ids: Sequence[UUID]) -> None:
    """`voice_calls.id` is the call's own `calls.id`, so the calls found are the rows."""
    if call_ids:
        await session.execute(text(_VOICE_CALL_ERASE_SQL), {"ids": list(call_ids)})


#: Pip's activity log names the lead or call it acted on in `object_id`, and its sentence,
#: arguments and Undo states can carry that person's name ("Change this lead's name to
#: ..."). Redaction on write removes digits, not names, so the ids are the predicate. A
#: waiting approval is expired with its arguments, so it can no longer run, and the Undo
#: states go so an Undo cannot write an erased name back.
_COPILOT_ACTION_ERASE_SQL = """
UPDATE copilot_actions SET
    summary = CASE WHEN summary IS NULL THEN NULL ELSE :mark END,
    args_redacted = CASE WHEN args_redacted IS NULL THEN NULL ELSE '{}'::jsonb END,
    prior_state = NULL,
    result_state = NULL,
    pending_args = NULL,
    undoable_until = NULL,
    decided_at = CASE WHEN status = 'pending_approval' THEN now() ELSE decided_at END,
    status = CASE WHEN status = 'pending_approval' THEN 'expired' ELSE status END,
    updated_at = now()
WHERE ((object_type = 'lead' AND object_id = ANY(:leads))
       OR (object_type = 'call' AND object_id = ANY(:calls)))
  AND (summary IS DISTINCT FROM :mark OR prior_state IS NOT NULL OR result_state IS NOT NULL
       OR pending_args IS NOT NULL OR args_redacted <> '{}'::jsonb)
"""


async def _erase_copilot_actions(
    session: AsyncSession, *, lead_ids: Sequence[UUID], call_ids: Sequence[UUID]
) -> int:
    """Empty Pip's activity rows about these leads and calls. Returns the row count."""
    if not lead_ids and not call_ids:
        return 0
    result = await session.execute(
        text(_COPILOT_ACTION_ERASE_SQL),
        {
            "mark": REDACTED_MARK,
            "leads": [str(lead) for lead in lead_ids],
            "calls": [str(call) for call in call_ids],
        },
    )
    return int(rowcount_of(result) or 0)


async def _erase_handoff_briefs(session: AsyncSession, *, call_ids: Sequence[UUID]) -> int:
    """Clear the model's account of what these calls were about. Returns the row count.

    IDEMPOTENT by predicate — `reason IS NOT NULL OR summary IS NOT NULL` — for
    `scrub_quotes_for_calls`' reason: arq re-runs this job on any storage failure, and a
    re-run must not report a second, larger count for work the first one already did.

    RLS scopes it to the tenant (hard rule 1). Only the count leaves: it travels into a
    proof that is filed and forwarded, and hard rule 6 does not stop being true inside a
    compliance artefact.

    ⚠ WHAT IT CANNOT REACH is `destination_e164`, and that is deliberate rather than
    missed. That column is a member of the CLIENT'S OWN STAFF on their own mobile — a
    different data principal, on a different lawful basis, whose number this request was
    not made by and cannot speak for. Clearing it would delete the client's record of
    which of their people took the call while removing nothing of the caller's, and the
    same number is on `agent_handoff_members` anyway, so it would not even be a deletion.
    Staff numbers end with the ENGAGEMENT, not with one caller's §12 request.
    """
    if not call_ids:
        return 0
    result = await session.execute(text(_HANDOFF_BRIEF_ERASE_SQL), {"ids": list(call_ids)})
    return int(rowcount_of(result) or 0)


# THE QUEUED JOB THAT STILL HOLDS THE BODY (P6.7's compliance half, finally reached).
#
# `outbox_messages.payload` is the CRM delivery body itself — a lead's name, number and
# every extracted field (`integrations/service.py`, and `db/registry.py` says so at
# length) — and the table has no `tenant_id`, so every tenant-scoped arm of both erasures
# was structurally blind to it. `prune_reliability_tables` only ever deletes `published`
# rows, so a DEAD LETTER holding one person's lead sits here for ever, outside every
# retention policy a tenant can set AND outside the erasure path, waiting for an operator
# replay that would deliver an erased person's data to a CRM.
#
# DELETED, not emptied: a payload is the whole of what a message IS. A row whose payload
# had been blanked would still be replayable, would still be counted in the DLQ depth an
# operator triages, and would publish a job with no arguments.
#
# EVERY STATUS, not just `failed`. A `pending` row is the one that would deliver this
# person's record AFTER the certificate was issued — `_erase_scheduled_callbacks`' exact
# argument — and a `published` one still holds the body until the 90-day reliability
# prune, which is 90 days of a copy we have certified as erased.
#
# SCOPED BY `payload->>'tenant_id'` AND NOT BY RLS, because there is no policy on this
# table to scope it (registry: the dispatcher must scan across tenants to order the queue
# by age). A payload with no `tenant_id` key is therefore never matched, which is correct
# in both directions: it cannot be attributed to this tenant, and the producers that omit
# it (`authn/service.py::_enqueue_auth_email`) carry a STAFF address rather than a
# caller's data.
#
# The digits matcher is `_KB_SUBJECT_MATCH_SQL`'s, verbatim, so `+91 98765 43210` and
# `9876543210` are one number — and it over-matches rather than under-matches by design:
# a false positive costs one queued message that named this person by coincidence, a
# false negative costs them their erasure.
#
# BATCHED (`_delete_in_batches`) for the reason that function gives: `payload::text` put
# through `regexp_replace` per row is unindexable by construction, and the outbox is the
# one table on this path whose row count is set by every tenant's traffic rather than by
# this tenant's.
#
# AND BY THE PERSON'S LEAD AND CALL IDS, because the number is masked in every delivery to
# an endpoint that did not opt into it (the default, `integrations.service.lead_payload`):
# such a body names this person by `data.lead_id` or `data.call_id` and their name, with no
# digits of theirs to match.
_OUTBOX_SUBJECT_SQL = """
DELETE FROM outbox_messages WHERE id IN (
  SELECT id FROM outbox_messages
  WHERE payload->>'tenant_id' = :tid
    AND (strpos(regexp_replace(payload::text, '[^0-9]', '', 'g'), :digits) > 0
      OR payload->'data'->>'lead_id' = ANY(CAST(:lead_ids AS text[]))
      OR payload->'data'->>'call_id' = ANY(CAST(:call_ids AS text[])))
  LIMIT :batch)
"""

# The same table on the tenant path, where the subject is "all of them" and there is
# nothing to match on — `copilot_memories`' reasoning exactly. Every queued or
# dead-lettered job for an account being wound down is a copy of that account's callers'
# data with no purpose left, and any of it still pending would fire against an
# organisation whose certificate says it holds nothing.
# Batched on the same argument. There is no regexp here, but `payload->>'tenant_id'` is
# still an expression over every row of a cross-tenant queue, and a wound-down account with
# a large dead-letter backlog is exactly the shape that makes it long.
_OUTBOX_TENANT_SQL = """
DELETE FROM outbox_messages WHERE id IN (
  SELECT id FROM outbox_messages WHERE payload->>'tenant_id' = :tid LIMIT :batch)
"""


async def _erase_outbox_messages(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    phone: str | None = None,
    lead_ids: Sequence[UUID] = (),
    call_ids: Sequence[UUID] = (),
) -> int:
    """Delete queued/dead-lettered job payloads holding this subject. Returns the count.

    `phone=None` is the tenant path: every message belonging to the account. Counts only
    leave — never a job name, never a payload (hard rule 6).
    """
    if phone is None:
        return await _delete_in_batches(session, _OUTBOX_TENANT_SQL, {"tid": str(tenant_id)})
    digits = "".join(character for character in phone if character.isdigit())[-10:]
    if not digits:
        return 0
    return await _delete_in_batches(
        session,
        _OUTBOX_SUBJECT_SQL,
        {
            "tid": str(tenant_id),
            "digits": digits,
            "lead_ids": [str(lead) for lead in lead_ids],
            "call_ids": [str(call) for call in call_ids],
        },
    )


# The events feed's copies of a subject (D-1049): by their lead or call, or by their number
# anywhere in the body (the last ten digits, as `_OUTBOX_SUBJECT_SQL`).
_INTEGRATION_EVENTS_SUBJECT_SQL = """
DELETE FROM integration_events WHERE id IN (
  SELECT id FROM integration_events
  WHERE strpos(regexp_replace(data::text, '[^0-9]', '', 'g'), :digits) > 0
     OR lead_id = ANY(CAST(:lead_ids AS uuid[]))
     OR call_id = ANY(CAST(:call_ids AS uuid[]))
  LIMIT :batch)
"""
_INTEGRATION_EVENTS_TENANT_SQL = (
    "DELETE FROM integration_events WHERE id IN (SELECT id FROM integration_events LIMIT :batch)"
)
#: Positions, not personal data, but an account erased whole keeps nothing.
_INTEGRATION_CURSORS_TENANT_SQL = "DELETE FROM integration_event_cursors"


async def _erase_integration_events(
    session: AsyncSession,
    *,
    phone: str | None = None,
    lead_ids: Sequence[UUID] = (),
    call_ids: Sequence[UUID] = (),
) -> int:
    """The events feed's copies of this subject (D-1049), the outbox arm's sibling: the
    same digits rule over the body, plus the lead and call columns. `phone=None` is the
    tenant path, every event and every cursor of the account. Counts only."""
    if phone is None:
        erased = await _delete_in_batches(session, _INTEGRATION_EVENTS_TENANT_SQL, {})
        await session.execute(text(_INTEGRATION_CURSORS_TENANT_SQL))
        return erased
    digits = "".join(character for character in phone if character.isdigit())[-10:]
    if not digits:
        return 0
    return await _delete_in_batches(
        session,
        _INTEGRATION_EVENTS_SUBJECT_SQL,
        {
            "digits": digits,
            "lead_ids": [str(lead) for lead in lead_ids],
            "call_ids": [str(call) for call in call_ids],
        },
    )


async def _search_knowledge_base(session: AsyncSession, *, phone: str) -> int:
    """How many knowledge documents mention this number. Reads; never writes.

    RLS scopes it to the tenant (hard rule 1). The count is all that leaves this function
    — no document id, no title, no content — because it travels into a proof that is
    filed and forwarded, and "which document" is a question the client answers on their
    own screen with their own access.
    """
    digits = "".join(character for character in phone if character.isdigit())[-10:]
    if not digits:
        return 0
    matched = (await session.execute(text(_KB_SUBJECT_MATCH_SQL), {"digits": digits})).scalar()
    return int(matched or 0)


#: Calls this account holds that NO erasure request can ever locate.
#:
#: The other party's column decides, exactly as it does everywhere else that has to name
#: the human on a call (`workers/optout._subject`, `api/worker/in_call_tools._subject`): inbound
#: means `from_e164`, outbound means `to_e164`. When that column is NULL there is nothing
#: for any of `execute_deletion_request`'s three predicates to match.
#:
#: `erased_subject_ref IS NULL` excludes a call an erasure already discharged — the arm
#: clears both numbers, so an erased call looks unidentified and would be reported as an
#: exposure for ever after.
#:
#: The content test is what keeps the number meaningful rather than alarming: a call whose
#: transcript the retention sweep already replaced with the marker and whose recording
#: pointer is gone holds nothing left to erase, so counting it would tell a data principal
#: about data that is not there.
_UNIDENTIFIED_CALLS_SQL = """
SELECT count(*) FROM calls c
WHERE c.erased_subject_ref IS NULL
  AND (CASE WHEN c.direction = 'inbound' THEN c.from_e164 ELSE c.to_e164 END) IS NULL
  AND (
        c.recording_url IS NOT NULL
     OR c.transfer_recording_url IS NOT NULL
     OR c.summary IS NOT NULL
     OR EXISTS (
          SELECT 1 FROM transcript_turns t
          WHERE t.call_id = c.id AND t.text <> :mark
        )
  )
"""


async def _count_unidentified_calls(session: AsyncSession) -> int:
    """How many calls this tenant holds that carry no party for a request to match.

    Reads; never writes. RLS scopes it to the tenant (hard rule 1), and the count is all
    that leaves — no call id — because it travels into a proof that is forwarded to
    someone who is not entitled to other callers' records.

    It is deliberately NOT restricted to the subject: a call that could be attributed to
    them would have been erased, so "how many of these were theirs" is the fact that does
    not exist. The certificate says that in words rather than implying otherwise with a
    smaller number.

    Unindexed by construction — `ix_calls_from_e164` is PARTIAL on `IS NOT NULL`, which is
    the complement of this predicate — so it scans the tenant's calls. That is affordable
    because it runs once per erasure request and never on a call path; an index whose only
    reader is this count would cost an insertion on every call placed.
    """
    matched = (
        await session.execute(text(_UNIDENTIFIED_CALLS_SQL), {"mark": REDACTED_MARK})
    ).scalar()
    return int(matched or 0)


async def execute_deletion_request(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """DPDP erasure for one phone number, with a proof certificate (SEC-COMP §4).

    Locate → erase → prove. The proof records counts and row hashes, never the number
    itself, so the certificate can be handed to the requester and kept indefinitely
    without becoming another copy of the data it attests was removed.
    """
    tenant_id = UUID(str(payload["tenant_id"]))
    request_id = UUID(str(payload["request_id"]))

    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                # Locked to commit: a re-driven copy of this job (`deletion.
                # redrive_stalled_erasure`) waits here and then finds the request completed,
                # instead of erasing again and overwriting the certificate.
                text(
                    "SELECT phone_e164, completed_at FROM deletion_requests WHERE id = :rid "
                    "FOR UPDATE"
                ),
                {"rid": request_id},
            )
        ).first()
        if row is None:
            return "not_found"
        completed_at = row[1]
        if completed_at is not None:
            # Idempotent: an erasure re-run must not produce a second, weaker proof.
            # Checked BEFORE the number is read, because a completed request no longer
            # has one — it is cleared by the write below (migration f4a8e1c07b62).
            return "already_completed"
        phone = str(row[0])

        # `erased_subject_ref` is in the predicate because the two phone columns are
        # CLEARED by the UPDATE below, so a call this subject's earlier erasure already
        # covered would otherwise be unreachable to this one — and records DO arrive for
        # it afterwards (a call still in flight when that erasure ran; D-310,
        # `compliance/deletion.refile_erasure_for_late_records`). Finding it again is the
        # difference between a standing instruction and one certificate.
        subject_handle = _hash(phone)
        leads = (
            (
                await session.execute(
                    text("SELECT id FROM leads WHERE phone_e164 = :phone"), {"phone": phone}
                )
            )
            .scalars()
            .all()
        )
        calls = (
            (
                await session.execute(
                    text(
                        f"SELECT c.id FROM calls c WHERE {SUBJECT_CALLS_SQL} "
                        "OR c.erased_subject_ref = :ref"
                    ),
                    {"phone": phone, "ref": subject_handle},
                )
            )
            .scalars()
            .all()
        )

        # Every subject a retained delivery body could be filed under, for THIS request.
        # The calls' own `lead_id` is unioned in as well as the phone-matched leads: a
        # `lead.*` body is keyed by the lead, and a lead whose own number was already
        # anonymized by an earlier sweep would not be in `leads` above even though its
        # body is plainly this person's. Belt and braces on the erasure side costs one
        # extra prefix listing; missing a copy costs a DPDP breach.
        linked_leads = (
            (
                (
                    await session.execute(
                        text(
                            "SELECT DISTINCT lead_id FROM calls "
                            "WHERE id = ANY(:ids) AND lead_id IS NOT NULL"
                        ),
                        {"ids": list(calls)},
                    )
                )
                .scalars()
                .all()
            )
            if calls
            else []
        )
        bodies_erased = await _erase_delivery_bodies(
            session,
            tenant_id=tenant_id,
            subjects=[("call", str(c)) for c in calls]
            + [("lead", str(lead)) for lead in {*leads, *linked_leads}],
        )

        turns_erased = 0
        extractions_erased = 0
        gap_quotes_erased = 0
        handoff_briefs_erased = 0
        recordings_in_floor = 0
        recordings_destroyed = 0
        payloads_erased = 0
        held_until: datetime | None = None
        if calls:
            payloads_erased = await _erase_engine_payloads(
                session, tenant_id=tenant_id, call_ids=list(calls)
            )
            recordings_in_floor, recordings_destroyed, held_until = await _erase_recordings(
                session,
                tenant_id=tenant_id,
                call_ids=list(calls),
                hold_deletion_request_id=request_id,
            )
            result = await session.execute(
                text(
                    "UPDATE transcript_turns SET text = :mark, text_redacted = :mark, "
                    "text_en = NULL, updated_at = now() WHERE call_id = ANY(:ids) "
                    # Turns an earlier certificate already erased (a call found again
                    # through `erased_subject_ref`) are not counted as erased by this one.
                    "AND (text IS DISTINCT FROM :mark OR text_redacted IS DISTINCT FROM :mark "
                    "OR text_en IS NOT NULL)"
                ),
                {"mark": REDACTED_MARK, "ids": list(calls)},
            )
            turns_erased = int(rowcount_of(result) or 0)
            await session.execute(
                text(
                    "UPDATE calls SET from_e164 = NULL, to_e164 = NULL, recording_url = NULL, "
                    # THE SECOND RECORDING'S POINTER TOO (D-533). `_erase_recordings` above
                    # has already destroyed or scheduled the object; leaving this column
                    # set would leave a key naming bytes that are gone, and the retention
                    # sweep would then try to delete them again.
                    "transfer_recording_url = NULL, "
                    "summary = NULL, summary_local = NULL, headline = NULL, next_step = NULL, "
                    "goal_reason = NULL, "
                    "insights = NULL, "
                    "erased_subject_ref = :ref, updated_at = now() "
                    "WHERE id = ANY(:ids)"
                ),
                {"ids": list(calls), "ref": subject_handle},
            )
            # The DERIVED copy. `call_extractions.data` is the caller's name, their
            # callback number and every schema field the model captured — erasing the
            # transcript and leaving this behind means the person is still on file, and
            # the proof certificate would have said otherwise.
            result = await session.execute(
                text(
                    # `scrubbed_at` for `_EXTRACTION_SQL`'s reason and by the same
                    # rule: whatever empties this row records that it did. The digest
                    # already skips an erased subject's calls whole (`erased_subject_ref`,
                    # `kb/insights.py`), so this stamp is not what protects them — it is
                    # what keeps ONE definition of "we destroyed this extraction" instead
                    # of one per sweep, which is how the marker stays true when the next
                    # reader asks a question the erasure predicate does not answer.
                    "UPDATE call_extractions SET data = '{}'::jsonb, moments = NULL, "
                    "errors = NULL, needs_review = NULL, unlisted = NULL, scrubbed_at = now(), "
                    "updated_at = now() "
                    "WHERE call_id = ANY(:ids) AND (data <> '{}'::jsonb OR unlisted IS NOT NULL)"
                ),
                {"ids": list(calls)},
            )
            extractions_erased = int(rowcount_of(result) or 0)
            # THE OTHER DERIVED COPY, and the one that had no path to it at all. The
            # knowledge-gap tables quote the caller — `question_redacted` is what they
            # ASKED — copied out of `transcript_turns.text_redacted` at detection time.
            # Scrubbing the transcript above does not reach those copies, and the
            # `ON DELETE CASCADE` on `knowledge_gap_occurrences.call_id` never fires
            # because this function does not DELETE a call, it empties one. So before
            # this, the last surviving record of what an erased caller said was the gap
            # card on their agent's dashboard. See `scrub_quotes_for_calls` for why the
            # counts stay and only the sentence goes.
            gap_quotes_erased = await scrub_quotes_for_calls(
                session, call_ids=list(calls), mark=REDACTED_MARK
            )
            # AND THE THIRD DERIVED COPY OF WHAT THIS CALLER SAID, which had no path to
            # the erasure at all and no retention category either — see
            # `_erase_handoff_briefs` for why "it is redacted on write" is not a defence
            # and why `destination_e164` is deliberately not touched.
            handoff_briefs_erased = await _erase_handoff_briefs(session, call_ids=list(calls))
            await _erase_team_alert_reasons(session, call_ids=list(calls))
            await _erase_voice_calls(session, call_ids=list(calls))
            # Test cases saved from these calls hold the caller's lines (`teach/test_cases`),
            # a copy emptying the call does not reach. A test run that asked one of them
            # copied its lines into `scenarios` and `results`, so the run goes first, while
            # the case it names can still be matched.
            await session.execute(
                text(
                    "DELETE FROM agent_test_runs r WHERE EXISTS ("
                    " SELECT 1 FROM agent_test_cases c,"
                    " jsonb_array_elements(COALESCE(r.scenarios, '[]'::jsonb)) s"
                    " WHERE c.source_call_id = ANY(:ids) AND s->>'case_id' = c.id::text)"
                ),
                {"ids": list(calls)},
            )
            await session.execute(
                text("DELETE FROM agent_test_cases WHERE source_call_id = ANY(:ids)"),
                {"ids": list(calls)},
            )
            # A test Pip prepared from one of these calls would reopen its form on an
            # erased call (D-822). Emptying a call does not delete it, so its CASCADE
            # never fires.
            await session.execute(
                text("DELETE FROM call_test_case_drafts WHERE call_id = ANY(:ids)"),
                {"ids": list(calls)},
            )
        if leads:
            await session.execute(
                text(
                    "UPDATE leads SET phone_e164 = :anon || right(replace(id::text, '-', ''), 12), "
                    "name = NULL, data = '{}'::jsonb, deleted_at = now(), updated_at = now() "
                    "WHERE id = ANY(:ids)"
                ),
                {"ids": list(leads), "anon": ANONYMIZED_PHONE[:9]},
            )
            # A hold is this person waiting to be called (D-716); releasing it after the
            # certificate would book a call-back for someone who asked to be forgotten.
            await session.execute(
                text("DELETE FROM lead_call_holds WHERE lead_id = ANY(:ids)"),
                {"ids": list(leads)},
            )

        # What Pip did about this person's leads and calls, by their ids (the log holds a
        # name where a number was redacted away).
        await _erase_copilot_actions(
            session, lead_ids=[*{*leads, *linked_leads}], call_ids=list(calls)
        )
        # What the team wrote about this person (W7.2): free prose that may name them.
        # By call as well as by lead, for a note filed under one of these calls.
        await session.execute(
            text("DELETE FROM lead_notes WHERE lead_id = ANY(:leads) OR call_id = ANY(:calls)"),
            {"leads": [*{*leads, *linked_leads}], "calls": list(calls)},
        )

        # KEYED ON THE NUMBER, not on `calls` or `leads`, and that is the point. A
        # campaign contact this person is on may have been uploaded and never dialled, so
        # there is no call to find them by and no lead either — which is exactly the row
        # that would have been dialled AFTER the certificate was issued.
        contacts_erased = await _erase_campaign_contacts(session, phone=phone)

        # AND THE SAME REACH FOR A PROMISE NOBODY HAS KEPT YET (D-514). Keyed on the number
        # for the identical reason: a call-back has no lead (the extraction has not run when
        # it is booked) and its `source_call_id` is nullable provenance, so neither of the
        # two scrubs above can find it — and a `scheduled` row is claimed from its own
        # instant onward, which is the row that would ring this person AFTER the certificate
        # was issued.
        callbacks_erased = await _erase_scheduled_callbacks(session, phone=phone)
        # Their Follow-up runs (D-940): the run's own copy of the number, and any run still
        # going, which would otherwise call or message them after the certificate.
        await _erase_follow_up_runs(session, phone=phone)

        # The "save our number" claim for this caller (D-746): keyed on a keyed hash of the
        # number, so the hash is derived here and the row deleted. A later booking would
        # then send the message again, which the erasure itself makes correct: nothing of
        # the earlier send remains to say otherwise.
        from apps.api.forwarding.save_number import caller_ref

        await session.execute(
            text("DELETE FROM save_number_messages WHERE caller_ref = :ref"),
            {"ref": caller_ref(tenant_id, phone)},
        )
        # A test call to this person saved their number among the account's test numbers,
        # offered under every Test call, whoever's phone it was.
        await session.execute(
            text(
                "UPDATE organizations SET test_numbers = array_remove(test_numbers, :phone), "
                "updated_at = now() WHERE :phone = ANY (test_numbers)"
            ),
            {"phone": phone},
        )

        # THE VECTOR STORE (D-503), and it is a THIRD reach rather than a consequence of
        # the two above. Scrubbing `transcript_turns` and emptying `call_extractions.data`
        # does not touch `caller_chunks`: an embedding is a copy of the sentence in a form
        # the erasure above cannot see, `tsv` is that sentence as lexemes, and the
        # `ON DELETE CASCADE` on `call_id` never fires because this function empties calls
        # rather than deleting them — the same sentence `scrub_quotes_for_calls` had to be
        # written to say about the gap tables. `caller_memories` goes in the same statement
        # pair, because a remembered fact and its projection must not be able to acquire two
        # different erasure stories.
        #
        # KEYED ON THE NUMBER FIRST (`subject_ref = ANY(caller_refs(...))`) and on the call
        # and lead ids only as belts: caller memory has no call to be found by, and a lead
        # an earlier sweep already anonymized has no number left to derive from.
        caller_vectors = await erase_subject_vectors(
            session,
            tenant_id=tenant_id,
            phone=phone,
            call_ids=list(calls),
            lead_ids=list(leads),
        )

        # THE CONSOLE CONVERSATION (D-540), reached by the same number. See
        # `_erase_copilot_turns`: turns are stored as said since D-788.
        copilot_turns_erased = await _erase_copilot_turns(session, phone=phone)
        # The assistant's distilled notes (D-893 F4), by the number's digits.
        copilot_memories_erased = await _erase_copilot_memories(session, phone=phone)

        # THE QUEUED AND DEAD-LETTERED JOBS (P6.7). Keyed on the number and NOT on the
        # calls above, for `_erase_campaign_contacts`' reason: a delivery that never
        # succeeded is filed under no call of ours, and a dead letter can outlive every
        # tenant-scoped row this request touched. See `_OUTBOX_SUBJECT_SQL`.
        outbox_erased = await _erase_outbox_messages(
            session,
            tenant_id=tenant_id,
            phone=phone,
            lead_ids=[*{*leads, *linked_leads}],
            call_ids=list(calls),
        )
        # THE EVENTS FEED (D-1049): the same events, kept 30 days for a reader that pulls.
        await _erase_integration_events(
            session, phone=phone, lead_ids=[*{*leads, *linked_leads}], call_ids=list(calls)
        )
        # The owner's alerts about them, which name the caller and can still be waiting
        # to go out (D-1048, D-1054).
        await _erase_owner_alerts(
            session, lead_ids=[*{*leads, *linked_leads}], call_ids=list(calls)
        )

        # THE DIALS ALREADY BOOKED AT THE VOICE PLATFORM to this person: `check_dispatch`
        # refuses a new dial to an erased number, but one handed over before this request
        # would still ring, and the platform refuses to delete a booked call's content
        # (409). Called off after commit by the recall job; after the outbox scrub above,
        # which would otherwise delete the job.
        dials_recalled = await enqueue_erasure_recall(
            session, tenant_id=tenant_id, call_ids=list(calls)
        )

        # LOOKED AT, never changed — see `_search_knowledge_base` for why the erasure
        # stops at a count. Run last, so a store this request could not reach has already
        # raised and the number is never reported on an erasure that then rolled back.
        kb_matches = await _search_knowledge_base(session, phone=phone)

        # COUNTED AFTER the erasure ran, which is what makes the number the RESIDUE rather
        # than the population: every call this request could reach has had its numbers
        # cleared and its `erased_subject_ref` stamped by now, so the predicate excludes
        # them and what remains is exactly the set no request can locate.
        unidentified = await _count_unidentified_calls(session)

        proof: dict[str, Any] = {
            "subject_hash": _hash(phone),
            "executed_at": datetime.now(UTC).isoformat(),
            "scope": {
                "calls": [_hash(str(c)) for c in calls],
                "leads": [_hash(str(lead)) for lead in leads],
                "transcript_turns_erased": turns_erased,
                # IN THE STORED PROOF, which is the durable record and not yet the
                # document. ⚠ THIS COMMENT USED TO SAY "ON THE CERTIFICATE, not just in
                # the log", AND THAT WAS NOT TRUE OF EITHER RENDERER: `scope` is a
                # WHITELIST both `deletion_proof.certificate` and `deletion_routes.
                # ErasureScopeOut` enumerate field by field, and neither enumerates this
                # one — so the number reached the row and stopped there, and a reader of
                # the certificate still could not tell whether the gap tables were reached
                # or forgotten again. The key stays (hard rule 4: proofs already carry it,
                # and nothing back-fills a durable row), and the SENTENCE in `actions`
                # below is what actually carries it to the reader — the same route
                # `webhook_deliveries`, `engine_payloads` and `campaign_contacts` take,
                # for the same reason: `actions` passes through verbatim, so a count added
                # there is not a wire-shape change.
                "knowledge_gap_quotes_erased": gap_quotes_erased,
                "call_extractions_erased": extractions_erased,
                # How many of those calls still held a recording pointer INSIDE the
                # 90-day floor when this erasure ran — i.e. how many audio files the
                # request could not lawfully destroy. Always written, including 0: on
                # this field "absent" means "an older worker did not record it" and
                # only a recorded 0 supports the certificate saying "none".
                FLOOR_COUNT_KEY: recordings_in_floor,
                # How many audio files this request actually DESTROYED — the ones past
                # the floor, where nothing required their retention. Nullable in the
                # certificate model for the same reason as the field above: a proof
                # written before this arm existed recorded no such number, and hard rule
                # 4 forbids back-filling one.
                DESTROYED_COUNT_KEY: recordings_destroyed,
                # When the LAST of the deferred ones is destroyed, so the certificate can
                # give the data principal a date instead of "treat the audio as still
                # existing indefinitely". Null when nothing was deferred.
                HOLD_UNTIL_KEY: held_until.isoformat() if held_until is not None else None,
                # In `scope` rather than only in `actions`, unlike the three counts
                # below it: the certificate's knowledge-base ENTRY reports this number
                # to the data principal, and an entry that carries a count needs the
                # count in the part of the proof the renderer reads by name.
                KB_MATCH_KEY: kb_matches,
                # In `scope` for the reason the key above is: the certificate has an ENTRY
                # that reports this number to the data principal, so the renderer must be
                # able to read it by name. It is the one count on this proof that is NOT
                # about the subject — see `_count_unidentified_calls`.
                UNIDENTIFIED_COUNT_KEY: unidentified,
                # IN `scope` AND NOT ONLY IN A SENTENCE, unlike the three counts below it.
                # A vector is the one copy of a person's words that nobody can read and
                # nobody will miss, so "we destroyed N of them" is exactly the claim a
                # certificate has to be able to make in a field a renderer reads by name —
                # a number only this file knew would be a promise with no reader.
                CALLER_VECTOR_KEY: caller_vectors.vectors,
                CALLER_MEMORY_KEY: caller_vectors.memories,
                # Read by name: the certificate says how many booked dials were asked to
                # be called off (D-810). The count the enqueue saw in this transaction; the
                # platform's answer comes after commit and is not claimed here.
                RECALLED_DIALS_KEY: dials_recalled,
            },
            "actions": {
                "calls": "phone numbers, recording pointer and summary cleared",
                "booked_dials": (
                    f"{dials_recalled} booked call(s) to this person not yet connected "
                    "asked to be called off at the voice platform before they ring"
                ),
                "recordings": (
                    f"{recordings_destroyed} audio file(s) destroyed in object storage; "
                    f"{recordings_in_floor} scheduled for destruction on expiry of the "
                    f"{RECORDING_FLOOR_DAYS}-day retention floor"
                ),
                "transcript_turns": "text and text_redacted replaced",
                # IN `actions` AND NOT IN `scope`, unlike the vector counts above: `scope`
                # is a whitelist two renderers enumerate field by field, and adding a key
                # there is a change to a published certificate model. This number belongs
                # in the sentence a data principal reads, and it is nearly always zero —
                # see `_erase_copilot_turns` for why that is the healthy answer.
                "copilot_conversation_turns": (
                    f"{copilot_turns_erased} in-app assistant conversation turn(s) "
                    "naming this number deleted"
                ),
                "copilot_memories": (
                    f"{copilot_memories_erased} in-app assistant note(s) naming this number deleted"
                ),
                # THE CALLER'S OWN QUESTION, which the gap tables copied out of
                # `transcript_turns.text_redacted` at detection time and which no other
                # line of this certificate accounts for. Counted in the sentence rather
                # than in `scope` for the reason the three below are, and reported at all
                # because "redacted is not erased": the sentence survived redaction
                # intact, so destroying it is work this document has to be able to state.
                "knowledge_gaps": (
                    f"{gap_quotes_erased} quoted caller question(s) and the agent's "
                    "replies to them removed from the knowledge-gap records; the counts "
                    "behind those records are kept, because the count is not this "
                    "person's data and the sentence is"
                ),
                # THE HANDOVER BRIEF (D-533). Counted in the sentence rather than in
                # `scope` for the reason the line above and the three below are: `scope`
                # is a whitelist both `deletion_proof.certificate` and
                # `deletion_routes.ErasureScopeOut` enumerate field by field, so a key
                # added there is a wire-shape change, while `actions` passes through
                # verbatim. Reported at all because "redacted is not erased": these two
                # sentences survived redaction whole, and they are a model's account of
                # what this caller wanted.
                "handoff_attempts": (
                    f"{handoff_briefs_erased} handover brief(s): the reason the caller "
                    "was put through to a person and the summary of what had been said "
                    "were cleared. The record that the handover happened, who took it "
                    "and how it ended is kept — that is the client's own, not this "
                    "person's, and the number that rang is a member of the client's "
                    "staff rather than the person who asked to be erased"
                ),
                "call_extractions": "extracted field payload cleared",
                "leads": "phone anonymized, name and extracted fields cleared",
                # THE QUEUED JOB THAT STILL HELD THE BODY (P6.7). Same placement and the
                # same reason as its neighbours; see `_OUTBOX_SUBJECT_SQL` for why the
                # row is deleted rather than emptied and why every status is in scope.
                "outbox_messages": (
                    f"{outbox_erased} queued or undelivered background job(s) carrying "
                    "this person's details deleted, so nothing still waiting to be sent "
                    "can deliver them after this certificate was issued"
                ),
                # Counted in the sentence rather than in `scope`, because the
                # certificate renderer builds `scope` from a fixed field list
                # (`compliance/deletion_proof.certificate`) and `actions` is the part
                # that passes through verbatim. A number a client can read beats a
                # number only this file knows.
                "webhook_deliveries": (
                    f"{bodies_erased} delivered CRM payload(s) deleted from object "
                    "storage and their references cleared"
                ),
                # Counted in the sentence rather than in `scope`, for the reason the line
                # above is: `scope` is a whitelist the certificate renderer and the
                # response model both enumerate, so a number added there is a wire-shape
                # change, and `actions` is the part that passes through verbatim.
                "engine_payloads": (
                    f"{payloads_erased} archived raw engine payload(s) deleted from "
                    "object storage and their references cleared"
                ),
                # The count is in the sentence for the same reason the two above are:
                # `scope` is a whitelist both the certificate renderer and the response
                # model enumerate, so a number added there is a wire-shape change.
                "campaign_contacts": (
                    f"{contacts_erased} uploaded campaign contact row(s): phone "
                    "anonymized, name, pasted columns and dedupe hash cleared, and the "
                    "row set to dnc_blocked so no campaign can dial it"
                ),
                "scheduled_callbacks": (
                    f"{callbacks_erased} promised call-back(s): phone anonymized, the "
                    "note about what was wanted cleared, and any call still to be placed "
                    "called off so nobody rings this person"
                ),
                "kb_sources": (
                    f"searched: {kb_matches} uploaded knowledge document(s) mention this "
                    "number. Client-authored content — read, not changed by this request"
                ),
                # Phrased around the SENTENCE and not around the vector: "6 embeddings were
                # nulled" tells a data principal nothing about whether their words are gone.
                # Written by `caller_erasure.erasure_sentence` so the tenant path below
                # cannot describe the same work in different words.
                "caller_chunks": erasure_sentence(caller_vectors),
                "usage_events": "retained — append-only ledger, carries no personal data",
                "consent_ledger": "retained — append-only proof that consent existed",
            },
            # Stated, not asserted. The wire token is kept as-is because it is written
            # into durable proofs that have already been rendered into certificates
            # somebody may be holding, and hard rule 4 forbids back-filling those; what
            # it MEANS is now settled rather than open, and the register in
            # `compliance/deletion.py` (ENGINE_OUTCOME) carries the settled version to
            # the reader. In short: this erasure cannot reach a vendor's copy, and the
            # obligation is carried by the `processor_erasure_tasks` rows opened just
            # below rather than by a hope that an API appears.
            "engine_deletion": "unconfirmed_pending_vendor_api",
        }

        # THE OBLIGATION THIS ERASURE COULD NOT DISCHARGE, RECORDED RATHER THAN IMPLIED
        # (D-433). Opened INSIDE the erasure's own transaction, so the tasks and the
        # certificate commit together: a certificate that tells a data principal "a
        # written request to the platform is how those copies go" while no task exists
        # is a promise with no keeper, and it is worse than not saying it.
        #
        # The vendor ids are read here rather than reused from `calls` above because
        # that query selects `id` only, and what a support desk needs quoted is the
        # vendor's OWN execution id. They are read BEFORE the erasure's UPDATEs would
        # matter — `engine_call_id` is not one of the columns an erasure clears, since
        # it names no person — and they are the whole point of the row: without them an
        # operator can only ask the vendor to delete "some calls".
        vendor_call_ids = (
            await session.execute(
                text(
                    "SELECT engine_call_id, carrier_call_id, carrier_recording_id "
                    "FROM calls WHERE id = ANY(:ids) ORDER BY engine_call_id"
                ),
                {"ids": list(calls)},
            )
        ).all()
        # Only a third-party engine's ids: one our own runtime minted names a row this
        # erasure has already reached, and is not id-shaped either (`OWN_RUNTIME_ENGINES`).
        engine_call_ids = engine_held_call_refs(
            str(row[0]) for row in vendor_call_ids if row[0] is not None
        )
        # A platform that deletes no single call is asked in writing (D-1097): its own task,
        # which only a person closes, and a proof that never says its copy is gone.
        by_hand = manual_erasure_refs(str(row[0]) for row in vendor_call_ids if row[0] is not None)
        # THINNESTAI (D-798): EVERY CALL'S CONTENT IS ASKED DELETED, in whichever workspace
        # holds it, after this commits (the outbox job). The person's CONTACT is erased only
        # in the client's own workspace (D-691): `DELETE /contacts/{id}` acts on a whole
        # workspace, and in our developer workspace it would take every other client's
        # history of this person with it. The `voice_engine` task below is confirmed by
        # code once the platform has confirmed both.
        contact_reference: str | None = None
        if engine_call_ids and deletes_call_content():
            await queue_engine_content_deletion(session, tenant_id=tenant_id, call_ids=list(calls))
            workspace = await own_workspace(tenant_id)
            if workspace is None:
                proof["actions"]["voice_platform"] = (
                    f"{len(engine_call_ids)} call record(s) also held by the voice platform: "
                    f"{VOICE_PLATFORM_CONTENT_DELETION_SENTENCE}"
                )
                proof["engine_deletion"] = VOICE_PLATFORM_CONTENT_DELETION
                contact_reference = CONTACT_NOT_ASKED
            else:
                proof["actions"]["voice_platform"] = (
                    f"{len(engine_call_ids)} call record(s) also held by the voice platform: "
                    f"{VOICE_PLATFORM_CONTENT_AND_CONTACT_SENTENCE}"
                )
                proof["engine_deletion"] = VOICE_PLATFORM_CONTENT_AND_CONTACT_DELETION
                await enqueue_outbox(
                    session,
                    # `engine_customer_data.ENGINE_CONTACT_ERASURE_JOB`, spelled as a literal so
                    # `scripts/check_job_wiring` reads the name at its enqueue site.
                    job="erase_engine_contact",
                    payload={
                        "tenant_id": str(tenant_id),
                        "request_id": str(request_id),
                        "subject": seal_subject(phone, request_id=request_id),
                    },
                )
        if by_hand:
            proof["actions"]["voice_platform_by_hand"] = (
                f"{len(by_hand)} call record(s) also held by a voice platform: "
                f"{MANUAL_ERASURE_SENTENCE}"
            )
            proof["engine_deletion"] = "unconfirmed_pending_vendor_api"
        # Calls carried on our own carrier before D-763, and that carrier's recordings of
        # them (D-668): quoted in the telephony task for the written request, the one
        # erasure path left for them now that no carrier client remains.
        carrier_call_ids = sorted(
            {str(row[1]) for row in vendor_call_ids if row[1] is not None}
            | {str(row[2]) for row in vendor_call_ids if row[2] is not None}
        )
        # THE ENGINE AND THE CARRIER ONLY, and leaving out speech and language is the design.
        #
        # A task exists to be CLOSED by a person. These two copies can be: each vendor
        # keys its records on an id we hold, and a written request naming them is
        # something a support desk can act on. The speech and language processors are
        # different in kind — neither exposes a per-subject handle we could even quote, so
        # a task against them could never move past `open` and would page every 30 days
        # forever. An alarm that cannot be resolved by any action is one people learn to
        # close without reading, which would cost us the tasks sitting next to it.
        #
        # Their gap is real and is NOT dropped: it is a standing structural fact rather
        # than a per-erasure errand, so it lives in the certificate's register
        # (`deletion.PROCESSOR_OUTCOME`, which names both) and in OPERATIONS §2 gate 36,
        # where the remedy actually is — a processing term for Sarvam, and Microsoft's
        # modified-abuse-monitoring approval for Azure, which removes the copy by never
        # creating it. A tenant erasure DOES open both, because ending an engagement is
        # the one moment a "delete everything you hold for this customer" letter to each
        # vendor is both meaningful and answerable.
        #
        # One call per processor because each task quotes ITS vendor's ids: the carrier
        # cannot act on an engine's execution id, nor the engine on a carrier's call id.
        if by_hand:
            await _owe_erasure_letter(session, tenant_id=tenant_id, request_id=request_id)
        for processor, refs in (
            ("voice_engine", engine_call_ids),
            ("voice_engine_manual", by_hand),
            ("telephony", carrier_call_ids),
        ):
            if refs:
                await open_tasks_for_request(
                    session,
                    tenant_id=tenant_id,
                    request_ref=request_id,
                    request_kind="subject",
                    subject_ref=subject_handle,
                    vendor_refs=refs,
                    processors=(processor,),
                    vendor_reference=contact_reference if processor == "voice_engine" else None,
                )
        # The number goes in the SAME write that records the proof. Until this statement
        # the row is the worker's only handle on the subject; after it, the row would
        # otherwise be the last surviving copy of a number we just certified as erased,
        # on a table no retention policy sweeps (migration f4a8e1c07b62). `subject_ref`
        # stays, so "have we already erased this person?" is still answerable to anyone
        # who holds the number — and to nobody who does not.
        await session.execute(
            text(
                "UPDATE deletion_requests SET completed_at = now(), proof = CAST(:proof AS jsonb),"
                " phone_e164 = NULL WHERE id = :rid"
            ),
            {"rid": request_id, "proof": json.dumps(proof)},
        )
        # The rights desk row this erasure answers closes now, not when it was filed.
        await answer_with_completed_erasure(
            session, deletion_request_id=request_id, subject_ref=subject_handle
        )

    if recordings_in_floor:
        # A WARNING, not an `alert()`: this is an expected, disclosed state under the
        # position the docs record, not a job that died, and an alarm that fires on
        # normal operation is an alarm nobody reads. It gives the floor decision (D-810)
        # a rate in the log stream: how often an erasure collides with it. Ids and counts
        # only.
        log.warning(
            _FLOOR_COLLISION_LOG,
            extra={"request_id": str(request_id), "recordings": recordings_in_floor},
        )
    log.info(
        "deletion_executed",
        extra={"request_id": str(request_id), "calls": len(calls), "leads": len(leads)},
    )
    return (
        f"erased calls={len(calls)} leads={len(leads)} turns={turns_erased} "
        f"bodies={bodies_erased} payloads={payloads_erased} "
        f"recordings={recordings_destroyed} floor_recordings={recordings_in_floor} "
        f"campaign_contacts={contacts_erased} callbacks={callbacks_erased} "
        f"handoff_briefs={handoff_briefs_erased} outbox={outbox_erased} "
        f"kb_matches={kb_matches} "
        f"caller_vectors={caller_vectors.vectors} caller_memories={caller_vectors.memories}"
    )


# --- TENANT-LEVEL ERASURE (FLOWS §9) -------------------------------------------------
#
# The per-subject erasure above answers one data principal's DPDP §12 request. This one
# answers the END OF AN ENGAGEMENT: the client organisation's instruction, executed by
# us, over every subject in the account at once. `apps/api/compliance/tenant_erasure.py`
# argues why the two are separate requests with separate tables and separate certificates
# — and why the MECHANISM is nevertheless this one module, reusing these statements,
# these object-store helpers and `recording_erasure_holds`.
#
# WHY IT IS ONE TRANSACTION AND HAS NO ROW BUDGET, unlike the nightly sweep.
# `sweep_tenant` may defer: a category it does not finish tonight it finishes tomorrow,
# and nothing downstream reads a "the sweep is complete" flag. A tenant erasure ends by
# writing `organizations.deleted_at` and a certificate that SAYS the data is gone, so a
# partial run that stamped either would be a document asserting something false. It
# therefore runs to completion or rolls back entirely, and it is batched only so the
# statements stay bounded rather than so the job can stop early. The clients this is for
# are Indian SMBs with thousands of calls, not millions; if that stops being true the fix
# is a resumable cursor ON THE REQUEST ROW, not a budget that silently half-erases.

#: Keyset page size for walking a tenant's calls and leads. Same order of magnitude as
#: `SWEEP_BATCH_ROWS` and for the same reason: keep each statement's row count bounded so
#: one enormous UPDATE cannot hold locks for the length of the whole erasure.
TENANT_ERASURE_BATCH = 500

# Keyset rather than OFFSET: the erasure UPDATEs the very rows it is paging over, and an
# OFFSET walk over a table being rewritten skips rows. `(created_at, id)` is unique and
# stable — `id` is uuid_v7 — so the cursor cannot repeat or miss a row.
_TENANT_CALL_PAGE_SQL = """
SELECT id, created_at FROM calls
WHERE (created_at, id) > (:after_at, :after_id)
ORDER BY created_at, id LIMIT :batch
"""

# The leads arm has no cursor because the UPDATE makes its own rows stop matching — the
# anonymized-phone prefix is the guard, exactly as `_LEAD_SQL` uses it, and keying on
# `name IS NOT NULL` would skip every lead whose caller never gave one.
_TENANT_LEAD_PAGE_SQL = """
SELECT id FROM leads
WHERE left(phone_e164, length(:anon)) <> :anon
ORDER BY created_at, id LIMIT :batch
"""

# `AND status = 'churned' AND deleted_at IS NULL` is not defensive decoration. The first
# is the invariant every reader of this column depends on (an erased tenant is always
# churned — `compliance/tenant_erasure.py` argues it, and migration f3a71c9e26b4 enforces
# it with a CHECK); the second makes the write single-shot, so a concurrent second
# erasure cannot restamp the instant on a certificate that has already been issued. A
# zero rowcount here is an invariant violation, not a no-op, and the caller raises.
#
# `erase_after = NULL` discharges the closure's deadline in the same write:
# `ck_organizations_deleted_implies_no_deadline` refuses an erased account that still has
# one, so a closed account erased before or on its date failed here and rolled back.
#
# The slug is released in the same write (D-954): renamed to `erased-` plus all 32
# hex of the id, so the web address can be given to a new account while the row stays for
# the ledgers that reference it. `organizations_slug_immutable` permits exactly this
# rename on an erased row and nothing else; `admin.service.assert_slug_available` refuses
# the prefix to every new account. The old slug comes back through the self-join because
# RETURNING sees only the new row; the certificate names the address it released.
_MARK_ERASED_SQL = """
UPDATE organizations o
SET deleted_at = now(), erase_after = NULL, updated_at = now(),
    slug = 'erased-' || replace(o.id::text, '-', '')
FROM organizations was
WHERE o.id = :tid AND was.id = o.id AND o.deleted_at IS NULL AND o.status = 'churned'
RETURNING was.slug
"""

# THE ERASED ACCOUNT MUST STOP COLLECTING (D-189).
#
# Every arm above erases what the tenant HAD. None of them stopped it acquiring more.
# `engine_agent_routes` is the one bridge from the voice platform's id space into ours
# (`workers/pipeline._resolve_agent`), the vendor's agent objects are still configured
# and the client's DID is still pointed at them, so the FIRST inbound call after the
# certificate was issued re-created a `calls` row, its transcript, its extraction, its
# lead and an archived engine payload — full caller records, under a `tenant_id` whose
# certificate says the account is erased and whose own people are locked out of every
# screen that could show them (`core/auth.py` refuses a churned org). Storage with no
# purpose and no reader is DPDP §8(7) on its own; a certificate that is false within
# minutes of being signed is worse. Measured against the live schema before the fix:
# the route resolved and the row inserted.
#
# Withdrawing the routing is the half that is OURS and it is a single statement in the
# erasure's own transaction, so it commits with `deleted_at` and the certificate or not
# at all. What it does NOT do is stop the vendor answering the phone — only removing the
# agent at the voice platform and releasing the number with the telephony provider does
# that, and both are outside this repository. The certificate says so rather than
# implying otherwise, and the operator's signal is automatic: the next call to that
# number arrives with a ref nothing maps, and `_ingest_stages` already raises
# `engine_agent_unmapped` for exactly that.
#
# REJECTED: calling `VoiceEngine.delete_agent` from here. It exists and is idempotent by
# contract, but it is a third-party round trip inside the one transaction that must not
# half-commit, and its failure mode would be an erasure that rolls back because a vendor
# was slow. The vendor-side deletion stays `unconfirmed_pending_vendor_api`, which is
# what the certificate has always claimed and all it has ever been able to.
#
# `active` is filtered in the WHERE so the count reports routes this erasure actually
# withdrew rather than every row the tenant ever had; a variant retired earlier
# (`agents/experiments.py`) is already inactive and was already collecting nothing.
#
# WHAT IT DOES NOT BREAK, checked rather than assumed. The retention sweep and the
# outbox dispatcher enumerate tenants with `SELECT DISTINCT tenant_id FROM
# engine_agent_routes` and are deliberately UNFILTERED on `active` (see `_tenants` above:
# offboarding is where the countdown STARTS), so an erased tenant's remaining rows keep
# ageing out on their own policy exactly as FLOWS §9 promises. What DOES stop is the
# agent and KB drift sweeps, which read `WHERE active` — and that is the right answer,
# not a gap: those sweeps exist to keep an agent we still operate faithful to what we
# published, and this account's agents are being abandoned to the vendor, which is the
# fact the certificate now states in words instead of leaving to a reader.
_WITHDRAW_ROUTES_SQL = """
UPDATE engine_agent_routes SET active = false, updated_at = now()
WHERE tenant_id = :tid AND active
"""


async def _erase_tenant_calls(
    session: AsyncSession, *, tenant_id: UUID, request_id: UUID
) -> tuple[dict[str, int], datetime | None]:
    """Erase the caller data on every call this tenant has. Returns the counts.

    Each page runs the SAME statements `execute_deletion_request` runs for one subject's
    calls — the recording split, the transcript mark, the personal-field clear, the
    derived extraction payload, the archived engine payloads, the delivered webhook
    bodies — so there is one definition
    of "what erasing a call means" and this path cannot drift from the per-subject one.
    """
    counts: dict[str, int] = {
        "calls_erased": 0,
        "transcript_turns_erased": 0,
        "knowledge_gap_quotes_erased": 0,
        # The handover briefs on this tenant's calls (D-533). Recorded in the proof and
        # reported in `actions`, and deliberately NOT in `tenant_erasure._SCOPE_COUNTS`,
        # for `engine_payloads_erased`' reason one entry down: that tuple is the API's
        # whitelist and widening it is a wire-shape change.
        "handoff_briefs_erased": 0,
        "call_extractions_erased": 0,
        "recordings_destroyed": 0,
        "recordings_within_trai_floor": 0,
        "webhook_bodies_erased": 0,
        # The account's uploaded files — knowledge documents AND carrier compliance
        # paperwork — which nothing swept until 18 Sep 2026 (see the arm for the two
        # comments that said otherwise). One counter for both because the certificate
        # sentence names them together: what a client wants to know is whether the files
        # they gave us are gone, not which bucket prefix each sat under.
        "uploaded_files_destroyed": 0,
        # A §12 request still queued when the account closed, whose subject number
        # outlived the closure that was supposed to erase it.
        "deletion_requests_scrubbed": 0,
        # Recorded in the proof, reported in `actions`, and deliberately NOT in
        # `tenant_erasure._SCOPE_COUNTS`: that tuple is the API's whitelist, and widening
        # it is a wire-shape change rather than a fact about this erasure. The stored
        # proof is a record of facts; the renderer takes what it understands.
        "engine_payloads_erased": 0,
    }
    held_until: datetime | None = None
    # The cursor's floor. `created_at` is NOT NULL on every row, so an epoch start is
    # strictly below every real value and needs no first-page special case.
    after_at = datetime(1970, 1, 1, tzinfo=UTC)
    after_id = UUID(int=0)

    while True:
        page = (
            await session.execute(
                text(_TENANT_CALL_PAGE_SQL),
                {"after_at": after_at, "after_id": after_id, "batch": TENANT_ERASURE_BATCH},
            )
        ).all()
        if not page:
            break
        call_ids = [UUID(str(row[0])) for row in page]
        after_id, after_at = UUID(str(page[-1][0])), page[-1][1]

        counts["engine_payloads_erased"] += await _erase_engine_payloads(
            session, tenant_id=tenant_id, call_ids=call_ids
        )
        in_floor, destroyed, page_held = await _erase_recordings(
            session,
            tenant_id=tenant_id,
            call_ids=call_ids,
            hold_deletion_request_id=None,
            hold_tenant_erasure_id=request_id,
        )
        counts["recordings_within_trai_floor"] += in_floor
        counts["recordings_destroyed"] += destroyed
        if page_held is not None and (held_until is None or page_held > held_until):
            held_until = page_held

        result = await session.execute(
            text(
                "UPDATE transcript_turns SET text = :mark, text_redacted = :mark, text_en = NULL, "
                "updated_at = now() WHERE call_id = ANY(:ids) AND text <> :mark"
            ),
            {"mark": REDACTED_MARK, "ids": call_ids},
        )
        counts["transcript_turns_erased"] += int(rowcount_of(result) or 0)

        await session.execute(
            text(
                "UPDATE calls SET from_e164 = NULL, to_e164 = NULL, recording_url = NULL, "
                # The second recording's pointer, for the reason the tenant-erasure arm
                # gives (D-533).
                "transfer_recording_url = NULL, "
                "summary = NULL, summary_local = NULL, headline = NULL, next_step = NULL, "
                "goal_reason = NULL, "
                "insights = NULL, "
                "updated_at = now() WHERE id = ANY(:ids)"
            ),
            {"ids": call_ids},
        )
        counts["calls_erased"] += len(call_ids)

        result = await session.execute(
            text(
                # `scrubbed_at`, as in both sweeps above — one definition of "we
                # destroyed this extraction", recorded by every path that does it.
                "UPDATE call_extractions SET data = '{}'::jsonb, moments = NULL, "
                "errors = NULL, needs_review = NULL, unlisted = NULL, scrubbed_at = now(), "
                "updated_at = now() "
                "WHERE call_id = ANY(:ids) AND (data <> '{}'::jsonb OR unlisted IS NOT NULL)"
            ),
            {"ids": call_ids},
        )
        counts["call_extractions_erased"] += int(rowcount_of(result) or 0)

        # The gap quotes, for `execute_deletion_request`'s reason. A tenant erasure that
        # left them would keep every caller's question on file for a client that no
        # longer exists.
        counts["knowledge_gap_quotes_erased"] += await scrub_quotes_for_calls(
            session, call_ids=call_ids, mark=REDACTED_MARK
        )

        # The handover briefs, for the same reason one statement up: a tenant erasure
        # that left them would keep a model's account of every caller who asked for a
        # person, for a client that no longer exists.
        counts["handoff_briefs_erased"] += await _erase_handoff_briefs(session, call_ids=call_ids)
        await _erase_team_alert_reasons(session, call_ids=call_ids)
        await _erase_voice_calls(session, call_ids=call_ids)

        counts["webhook_bodies_erased"] += await _erase_delivery_bodies(
            session,
            tenant_id=tenant_id,
            subjects=[("call", str(cid)) for cid in call_ids],
        )
    return counts, held_until


async def _erase_tenant_leads(session: AsyncSession, *, tenant_id: UUID) -> tuple[int, int]:
    """Anonymize every lead this tenant holds. Returns (leads, delivery bodies).

    Never a DELETE, for the reason `_LEAD_SQL` gives: leads carry FKs from `lead_events`
    and are referenced by `calls`, and anonymizing keeps the funnel countable while
    removing the person.
    """
    leads_erased = 0
    bodies = 0
    anon = ANONYMIZED_PHONE[:9]
    while True:
        page = (
            (
                await session.execute(
                    text(_TENANT_LEAD_PAGE_SQL),
                    {"anon": anon, "batch": TENANT_ERASURE_BATCH},
                )
            )
            .scalars()
            .all()
        )
        if not page:
            return leads_erased, bodies
        lead_ids = [UUID(str(lid)) for lid in page]
        # BEFORE the UPDATE: the body key is built from the lead id, which survives, but
        # keeping the two adjacent means a crash between them leaves the object findable
        # by the same prefix on the retry rather than only by a re-listing.
        bodies += await _erase_delivery_bodies(
            session, tenant_id=tenant_id, subjects=[("lead", str(lid)) for lid in lead_ids]
        )
        await session.execute(
            text(
                "UPDATE leads SET phone_e164 = :anon || right(replace(id::text, '-', ''), 12), "
                "name = NULL, data = '{}'::jsonb, deleted_at = COALESCE(deleted_at, now()), "
                "updated_at = now() WHERE id = ANY(:ids)"
            ),
            {"ids": lead_ids, "anon": anon},
        )
        leads_erased += len(lead_ids)


#: Does this account hold anything under the knowledge-upload prefix? Scoped by RLS like
#: every other read here — the question is about THIS tenant, and `LIMIT 1` because the
#: answer is only ever "is it worth a list call". The first run's spoken brief is stored
#: under the same prefix (`first_run/routes.py`, `kb_object_key`) with no `kb_uploads` row,
#: so its table answers too; it is read before that table's rows are deleted below.
_HAS_KB_UPLOAD_SQL: Final = (
    "SELECT 1 FROM kb_uploads UNION ALL SELECT 1 FROM first_run_recordings LIMIT 1"
)

#: The same question for the carrier compliance paperwork.
_HAS_CARRIER_DOCUMENT_SQL: Final = "SELECT 1 FROM carrier_compliance_applications LIMIT 1"

#: And for the KYC documents a client uploaded (D-692).
_HAS_KYC_DOCUMENT_SQL: Final = "SELECT 1 FROM kyc_documents LIMIT 1"


#: Closes every §12 request still open when the account is erased, and clears any number a
#: completed row still holds. `subject_hash` is copied from `subject_ref` into the proof so
#: the per-subject certificate lines up with the subject-access export, as on a request the
#: worker completed itself.
_CLOSE_OPEN_DELETION_REQUESTS_SQL = (
    "UPDATE deletion_requests SET "
    "proof = CASE WHEN completed_at IS NULL "
    "THEN jsonb_set(CAST(:proof AS jsonb), '{subject_hash}', to_jsonb(subject_ref)) "
    "ELSE proof END, "
    "completed_at = COALESCE(completed_at, now()), phone_e164 = NULL "
    "WHERE completed_at IS NULL OR phone_e164 IS NOT NULL"
)


async def execute_tenant_erasure(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """Erase every caller record this tenant holds, then mark the organisation deleted.

    THE ORDER IS THE WHOLE DESIGN. `organizations.deleted_at` is written LAST, in the same
    transaction as the proof, so the column can only ever mean "the erasure below
    completed". Written first it would mean "an erasure was started", which is a
    different claim and the one that nine readers — every membership resolution, the dial
    gate, the invitation gate, the directory — would have believed.

    Idempotent on `completed_at`, like `execute_deletion_request`: a re-run must not
    produce a second, weaker proof, and arq WILL re-run this if the object store raises
    (`StorageUnavailableError` is an `arq.Retry`; the transaction rolls back, `deleted_at`
    stays NULL and the retry redoes the whole thing).

    Hard rule 4 is a constraint this had to solve rather than bend. Nothing in
    `db/registry.APPEND_ONLY_TABLES` is touched: `usage_events`, `consent_ledger`,
    `credit_ledger`, `one_time_charges`, `whatsapp_alert_optin_ledger`,
    `preference_scrub_runs` and `audit_log` are all left exactly as they are, and the
    certificate says so in the words a client can read
    (`tenant_erasure.TENANT_ERASURE_LIMITATIONS`). `consent_ledger` and `audit_log` do
    carry caller numbers; the register states that rather than hiding it, because the
    alternative — a compensating "erased" entry that did not actually remove the number —
    would be a ledger entry whose only function is to make a certificate look complete.

    Hard rule 6: ids and counts in every log line. No number, no transcript text, no
    extraction payload, and no object key (a delivery-body key contains the subject's
    row id).
    """
    tenant_id = UUID(str(payload["tenant_id"]))
    request_id = UUID(str(payload["request_id"]))

    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                # Locked to commit, as `execute_deletion_request` is: a re-driven copy
                # (`tenant_erasure._redrive_if_stalled`) waits here and then finds the
                # request completed, instead of running every arm again (object-store
                # deletions included) and then failing on the `deleted_at` invariant.
                text("SELECT completed_at FROM tenant_erasure_requests WHERE id = :rid FOR UPDATE"),
                {"rid": request_id},
            )
        ).first()
        if row is None:
            return "not_found"
        if row[0] is not None:
            return "already_completed"

        # BEFORE the call arm clears the numbers: the voice platform's contacts in our shared
        # developer workspace can only be found by them (D-922). Sealed onto the job below.
        developer_parties = (
            await developer_workspace_parties(session) if deletes_call_content() else []
        )
        counts, held_until = await _erase_tenant_calls(
            session, tenant_id=tenant_id, request_id=request_id
        )
        leads_erased, lead_bodies = await _erase_tenant_leads(session, tenant_id=tenant_id)
        counts["leads_erased"] = leads_erased
        counts["webhook_bodies_erased"] += lead_bodies
        # UNPAGED, unlike the two above, and deliberately: this is ONE statement over one
        # tenant's contact rows with no object-store round trip in it, so the row budget
        # the paging exists to bound does not apply. `_erase_tenant_calls` pages because
        # each page issues object deletions; `_erase_tenant_leads` pages because each page
        # lists a prefix per lead. This touches neither.
        counts["campaign_contacts_erased"] = await _erase_campaign_contacts(session)
        # Its twin, one table along (D-514). Unpaged for the same reason as the line above.
        counts["scheduled_callbacks"] = await _erase_scheduled_callbacks(session)
        # Follow-up runs (D-940): stopped, and their copy of each number anonymized.
        await _erase_follow_up_runs(session)
        await session.execute(
            text("UPDATE follow_ups SET status = 'off', updated_at = now() WHERE status <> 'off'")
        )
        # THE QUEUED AND DEAD-LETTERED JOBS (P6.7), which no arm above can see: the table
        # has no `tenant_id` and no RLS policy, so it is reached by the tenant id inside
        # the payload. Unconditional over this account for `copilot_memories`' reason —
        # when the subject is "all of them" there is nothing to match on — and it is the
        # one arm that also stops a wound-down account still DOING something: a pending
        # delivery would otherwise fire against an organisation whose certificate says it
        # holds nothing.
        counts["outbox_messages_erased"] = await _erase_outbox_messages(
            session, tenant_id=tenant_id
        )
        # The events feed and its cursors (D-1049), unconditional for the reason above.
        counts["integration_events_erased"] = await _erase_integration_events(session)
        # WHAT THE COPILOT REMEMBERED (migration d4a9c17e6b02). UNPAGED and UNCONDITIONAL,
        # and both halves are the decision.
        #
        # Unpaged for `_erase_campaign_contacts`' reason: one statement over one tenant's
        # rows with no object-store round trip in it, so the budget the paging exists to
        # bound does not apply.
        #
        # Unconditional — a DELETE of every row, not a match-and-blank — because there is
        # nothing to match on. `copilot/memory.redacted_content` keeps IDENTIFIERS out
        # (phone, email, Aadhaar, PAN, card, OTP, UPI), which is what makes these rows safe
        # to hold at all; what it cannot recognise is a PROPER NOUN, so a staff member who
        # typed a caller's first name into the ask box left it here. The per-subject
        # erasure (`execute_deletion_request`) is keyed on a PHONE NUMBER and therefore
        # cannot reach that row by any predicate. Offboarding can, by destroying all of
        # them, so it does — and the certificate says so in words rather than leaving a
        # reader to infer it from a count.
        memories = await session.execute(text("DELETE FROM copilot_memories"))
        counts["copilot_memories_erased"] = int(rowcount_of(memories) or 0)
        # The team's notes on its leads and calls (W7.2): prose a person typed.
        await session.execute(text("DELETE FROM lead_notes"))
        # AND THE CONVERSATION ITSELF (D-540). Unpaged and unconditional for the line
        # above's reasons, both of which apply unchanged — one statement over one tenant's
        # rows with no object-store round trip, and nothing to match on, because
        # `copilot/transcript.py` keeps IDENTIFIERS out and cannot recognise a proper
        # noun. Offboarding is the one path that can reach a first name a staff member
        # typed, so it destroys every row rather than matching any.
        turns = await session.execute(text("DELETE FROM copilot_conversation_turns"))
        counts["copilot_turns_erased"] = int(rowcount_of(turns) or 0)
        # AND THE FILES PEOPLE ATTACHED TO PIP (D-781), the objects before the rows, by the
        # account's whole prefix so an object whose row never landed goes too. A deployment
        # with no uploads bucket can hold none; one that once had rows and lost its bucket
        # credential RAISES here rather than certifying a deletion it could not perform.
        has_uploads = (await session.execute(text("SELECT 1 FROM copilot_uploads LIMIT 1"))).first()
        if storage.uploads_configured() or has_uploads is not None:
            attached = await storage.upload_keys_under(
                storage.copilot_upload_scope_prefix(str(tenant_id))
            )
            if attached:
                await storage.delete_uploads(attached)
                counts["uploaded_files_destroyed"] += len(attached)
        uploads_erased = await session.execute(text("DELETE FROM copilot_uploads"))
        counts["copilot_uploads_erased"] = int(rowcount_of(uploads_erased) or 0)
        # AND THE ASSISTANT'S ACTIVITY LOG AND BACKGROUND JOBS (D-694). The log first: its
        # rows point at jobs (`job_id`, SET NULL), so this order deletes each row once.
        actions = await session.execute(text("DELETE FROM copilot_actions"))
        counts["copilot_actions_erased"] = int(rowcount_of(actions) or 0)
        # How each answer went and its thumbs (D-937): tool names, ids and a vote.
        outcomes = await session.execute(text("DELETE FROM copilot_answer_outcomes"))
        counts["copilot_answer_outcomes_erased"] = int(rowcount_of(outcomes) or 0)
        # The account's API keys and their activity log (D-1047). The log first: its rows
        # reference the keys, and a key outliving its account is a credential for nothing.
        await session.execute(text("DELETE FROM api_requests"))
        keys_erased = await session.execute(text("DELETE FROM api_keys"))
        counts["api_keys_erased"] = int(rowcount_of(keys_erased) or 0)
        # The routines and their runs (migration d3a7f5c19e42) BEFORE the jobs their runs
        # point at: a routine's instruction is prose a person typed, the same shape as the
        # conversation above, and runs cascade with their routine.
        await session.execute(text("DELETE FROM copilot_routine_runs"))
        routines_erased = await session.execute(text("DELETE FROM copilot_routines"))
        counts["copilot_routines_erased"] = int(rowcount_of(routines_erased) or 0)
        # Plans (D-893) before the campaigns their dialling plans created; targets go with
        # their plan.
        await session.execute(text("DELETE FROM copilot_plan_targets"))
        plans_erased = await session.execute(text("DELETE FROM copilot_plans"))
        counts["copilot_plans_erased"] = int(rowcount_of(plans_erased) or 0)
        # The home screen's pinned charts (D-934): a chart name and a window, no figures.
        await session.execute(text("DELETE FROM dashboard_pins"))
        copilot_jobs = await session.execute(text("DELETE FROM copilot_jobs"))
        counts["copilot_jobs_erased"] = int(rowcount_of(copilot_jobs) or 0)
        # The auto-healer's backup phone (D-701): a staff number, gone with the account.
        await session.execute(text("DELETE FROM heal_fallback_phones"))
        # Forwarded numbers (D-746): the business's own numbers and their tests (which go with
        # their line), the platform legs of those tests, and the once-per-caller message
        # claims (keyed hashes of callers' numbers).
        await session.execute(text("DELETE FROM forwarded_lines"))
        await session.execute(
            text("DELETE FROM forwarding_test_legs WHERE tenant_id = :tid"), {"tid": tenant_id}
        )
        await session.execute(text("DELETE FROM save_number_messages"))
        # The client's own WhatsApp accounts and their templates (D-784): the business's own
        # number and message wording, gone with the account. Templates first (they point at
        # their account); the business token is an `integration_credentials` row.
        await session.execute(text("DELETE FROM whatsapp_templates"))
        await session.execute(text("DELETE FROM whatsapp_accounts"))
        # Which announcements the account put away and how far each person read the bell
        # (D-869): the account's own state, gone with it.
        await session.execute(text("DELETE FROM announcement_dismissals"))
        await session.execute(text("DELETE FROM notification_reads"))
        # Alert choices and the alert gate's record (D-1048): ids and our own sentences.
        await session.execute(text("DELETE FROM notification_preferences"))
        await session.execute(text("DELETE FROM notification_deliveries"))
        # Phone-alert devices (D-1054): push endpoints and keys, gone with the account.
        await session.execute(text("DELETE FROM push_subscriptions"))
        # Requests for more calls at once: the account's own asks and our answers.
        await session.execute(text("DELETE FROM call_line_requests"))
        # Pip's notes (D-936): ids and counts about this account, gone with it.
        await session.execute(text("DELETE FROM copilot_notes"))
        # The teach box and the improvement loop: saved tests hold callers' redacted lines,
        # and the facts, teachings and waiting rules are the business's own words. Test runs
        # carry copies of those saved lines; the owner's "this test is wrong" labels point at
        # them.
        await session.execute(text("DELETE FROM agent_test_labels"))
        await session.execute(text("DELETE FROM agent_test_runs"))
        await session.execute(text("DELETE FROM agent_test_cases"))
        await session.execute(text("DELETE FROM call_test_case_drafts"))
        await session.execute(text("DELETE FROM agent_rule_proposals"))
        # How the owner taught each agent to sound: the business's own words.
        await session.execute(text("DELETE FROM agent_voice_notes"))
        await session.execute(text("DELETE FROM kb_facts"))
        await session.execute(text("DELETE FROM kb_teachings"))
        await session.execute(text("DELETE FROM teach_questions"))
        # What the owner gave each campaign to work from (D-992): their notes, links and
        # the answers they wrote to questions its calls raised — the business's own words,
        # like the facts above. A file material's object sits under the account's upload
        # prefix, which the sweep below removes.
        await session.execute(text("DELETE FROM campaign_materials"))
        await session.execute(text("DELETE FROM campaign_sources"))
        # The company training (founder, 16 Nov 2026): the owner's overview, the training
        # every agent was given and what it was written from, the business's own words.
        await session.execute(text("DELETE FROM company_training_materials"))
        await session.execute(text("DELETE FROM company_trainings"))
        # Every saved version of each campaign's and line's script (D-1039): the business's
        # own words, like the scripts themselves.
        await session.execute(text("DELETE FROM script_versions"))
        # Pip's weekly paragraphs about the account: the account's own figures and names.
        await session.execute(text("DELETE FROM weekly_summaries"))
        # Inbound lines (D-997): the owner's main task and each line's script, the business's
        # own words. Numbers and calls keep their rows; their line link empties with it.
        await session.execute(text("DELETE FROM inbound_line_sources"))
        await session.execute(text("DELETE FROM inbound_lines"))
        # Leads held after hours for release (D-716): a hold left behind could still be
        # released into a call-back after the certificate said the account holds nothing.
        await session.execute(text("DELETE FROM lead_call_holds"))
        # The AI-written examples (D-827): written from the business's details and its
        # callers' redacted questions, so they go with the account.
        await session.execute(text("DELETE FROM business_copies"))
        # The first run (D-855): the owner's brief and the words heard from its recordings
        # (the audio was deleted when heard; any left sits under the account's upload prefix
        # swept below).
        holds_kb_objects = (await session.execute(text(_HAS_KB_UPLOAD_SQL))).first() is not None
        await session.execute(text("DELETE FROM first_run_recordings"))
        await session.execute(text("DELETE FROM first_runs"))
        # The go-live guide and the agents' move records (D-859): ids and our codes only,
        # but the account's own, so they go with it.
        await session.execute(text("DELETE FROM agent_workspace_moves"))
        await session.execute(text("DELETE FROM go_live_guides"))
        await session.execute(text("DELETE FROM agent_test_copies"))
        await session.execute(text("DELETE FROM agent_engine_retirements"))
        # What our own call loop holds for this client (D-1097): the agents with their
        # scripts and the staff number they hand over to, and its call rows.
        await session.execute(text("DELETE FROM voice_calls"))
        await session.execute(text("DELETE FROM pipecat_agents"))
        # THE UPLOADED FILES, WHICH TWO COMMENTS ASSERTED THIS ARM ALREADY SWEPT AND WHICH
        # IT DID NOT (18 Sep 2026). `kb/uploads.py` said an orphaned object sat in the
        # tenant's own prefix "so an offboarding still sweeps it up" and `storage.py` said
        # `carrier_application_prefix` existed so "an ACCOUNT offboarding does" reach those
        # files. Neither was true: this function enumerated `webhook-bodies/` and
        # `engine-payloads/` and no other prefix. So a closed account's knowledge uploads —
        # and its carrier compliance paperwork, which is the business's IDENTITY AND
        # REGISTRATION DOCUMENTS filed for the DoT KYC gate — stayed in the bucket, bounded
        # only by the object-lifecycle ceiling that `infra/README.md` records as never
        # having been applied to a real bucket.
        #
        # ONE LIST PER PREFIX, NOT ONE PER ROW, and the account's OWN ROWS decide whether we
        # list at all. `keys_under` on the account prefix reaches every object beneath it,
        # so it needs no per-upload iteration — but a list is an object-store round trip,
        # and every other arm here reaches storage only when this tenant's rows say there is
        # something to reach (the webhook-body arm's `has_endpoint` check makes exactly this
        # argument: a storage outage must not break erasures that have nothing in storage).
        #
        # ⚠ **THE RESIDUE THIS LEAVES, STATED RATHER THAN GLOSSED.** An object written by an
        # upload whose transaction then rolled back has no row, so an account that has NEVER
        # completed an upload and holds only such an orphan is not listed and keeps it. That
        # is the harmless case `kb/uploads.py` documents — unreachable, no row, no reference
        # anywhere — and catching it would mean listing the object store for every account
        # that never uploaded anything. An account with any real upload has its whole folder
        # emptied, orphan included.
        # WRITTEN OUT TWICE RATHER THAN LOOPED, and both attempts at being clever were
        # refused by `scripts/check_raw_sql.py` — correctly, twice. The first interpolated
        # the table name into an f-string, which is the shape that guard exists to keep out
        # of this repo whether or not the value is a constant today, because the next edit
        # is the one that makes it a variable. The second kept literal statements but passed
        # them through a loop variable, which the guard also cannot trace to a literal — and
        # a guard that cannot trace the text is a guard that has stopped working. Two
        # spelled-out pairs are duller and are the only version either of us can verify.
        if holds_kb_objects:
            uploaded = await storage.keys_under(storage.kb_tenant_prefix(tenant_id=tenant_id))
            if uploaded:
                await storage.delete_objects(uploaded)
                counts["uploaded_files_destroyed"] += len(uploaded)
        if (await session.execute(text(_HAS_CARRIER_DOCUMENT_SQL))).first() is not None:
            filed = await storage.keys_under(storage.carrier_tenant_prefix(tenant_id=tenant_id))
            if filed:
                await storage.delete_objects(filed)
                counts["uploaded_files_destroyed"] += len(filed)
        if (await session.execute(text(_HAS_KYC_DOCUMENT_SQL))).first() is not None:
            kyc_files = await storage.keys_under(storage.kyc_tenant_prefix(tenant_id=tenant_id))
            if kyc_files:
                await storage.delete_objects(kyc_files)
                counts["uploaded_files_destroyed"] += len(kyc_files)
        # A §12 REQUEST STILL QUEUED WHEN THE ACCOUNT CLOSES. `assert_erasable` refuses an
        # account that is not already `churned`, which is a PRECONDITION and not a proof
        # that no request is open. This erasure covers every subject the account holds, so
        # it CLOSES those requests, clearing the number in the same write as
        # `execute_deletion_request` does; the row stays as the record that somebody asked.
        # Closed rather than blanked: a blanked request that stays open collides with a
        # second one on `uq_deletion_requests_open_subject` as (tenant, '') and rolls this
        # erasure back, and a lone one never closes, so `erasure_requests_overdue` pages
        # for it indefinitely.
        pending = await session.execute(
            text(_CLOSE_OPEN_DELETION_REQUESTS_SQL),
            {
                "proof": json.dumps(
                    {
                        "executed_at": datetime.now(UTC).isoformat(),
                        "tenant_erasure_id": str(request_id),
                        "scope": {},
                        "actions": {
                            "account": (
                                "erased with the whole account; the account's erasure "
                                "certificate records what was done"
                            )
                        },
                    }
                )
            },
        )
        counts["deletion_requests_scrubbed"] = int(rowcount_of(pending) or 0)
        # The client's rights desk (D-943): its log of its customers' requests, named by
        # `subject_ref`. The client's own record, gone with the client; the erasure
        # requests above stay because they are OUR certificate.
        await session.execute(text("DELETE FROM data_rights_requests"))
        # The client's escalation roster (D-695): staff names and mobiles, whose numbers end
        # with the engagement. `agent_handoff_members` cascades from it.
        await session.execute(text("DELETE FROM business_contacts"))
        # The team addresses that hear about calls (D-904, D-967): staff emails and WhatsApp
        # numbers, ending with the engagement as the roster does. The delivery records go
        # first because they reference the address (RESTRICT), then the rules.
        await session.execute(text("DELETE FROM team_alerts"))
        await session.execute(text("DELETE FROM team_alert_rules"))
        await session.execute(text("DELETE FROM team_alert_contacts"))
        # EVERY CALLER'S VECTORS AND EVERY REMEMBERED FACT (D-503). UNCONDITIONAL, for
        # `copilot_memories`' reason one line up: when the subject is "all of them" there is
        # nothing to match on, and a predicate would leave behind exactly the rows whose
        # number an earlier sweep had already anonymized. Scrubbed rather than deleted, so
        # the ingestion sweep cannot re-project what this just forgot.
        caller_vectors = await erase_tenant_vectors(session, tenant_id=tenant_id)
        counts["caller_vectors_erased"] = caller_vectors.vectors
        counts["caller_memories_erased"] = caller_vectors.memories
        # THE COPY THAT IS NOT IN THIS DATABASE (TRD §6.3). Box 3
        # holds a document per published chunk of this account's knowledge, and §8.4 kept
        # `kb_documents` ours precisely BECAUSE a DPDP erasure has to be a statement we can
        # prove returned zero rows — the obligation follows the copy that decision created.
        #
        # **IT RAISES RATHER THAN DEGRADING, WHICH IS UNLIKE EVERY OTHER SUPERMEMORY PATH**
        # (`retrieval/supermemory_index.purge_tenant_index` argues it): search degrades
        # because the client's question is answerable out of Postgres, and an erasure is not
        # answerable out of anything. A refusal rolls this transaction back whole —
        # `deleted_at` stays NULL, no certificate is written, arq retries — which is
        # `StorageUnavailableError`'s shape on the recordings arm, for its reason.
        counts["indexed_documents_purged"] = await purge_tenant_index(session, tenant_id=tenant_id)
        # BEFORE the mark, in the same transaction: see `_WITHDRAW_ROUTES_SQL`. An
        # erased account must stop acquiring caller records, and this is the half of
        # that which is ours to perform.
        withdrawn = await session.execute(text(_WITHDRAW_ROUTES_SQL), {"tid": tenant_id})
        counts["engine_routes_withdrawn"] = int(rowcount_of(withdrawn) or 0)

        marked = (await session.execute(text(_MARK_ERASED_SQL), {"tid": tenant_id})).all()
        if len(marked) != 1:
            # The precondition the API checked has changed underneath us, or the
            # invariant is broken. Either way the certificate must not be written: a
            # proof that says "this organisation is erased" over a row that is not is
            # the one lie a compliance document cannot contain. Raising rolls the whole
            # transaction back, so nothing was erased either.
            alert(
                "WORKER_TERMINAL",
                "tenant_erasure_mark_failed",
                detail="organizations.deleted_at was not set; nothing was erased",
                tenant_id=str(tenant_id),
                request_id=str(request_id),
            )
            raise RuntimeError(
                f"tenant erasure could not set organizations.deleted_at (request_id={request_id})"
            )

        proof: dict[str, Any] = {
            "tenant_id": str(tenant_id),
            "executed_at": datetime.now(UTC).isoformat(),
            "scope": {
                **counts,
                HOLD_UNTIL_KEY: held_until.isoformat() if held_until is not None else None,
            },
            "actions": {
                "organizations": (
                    "marked deleted; no membership resolves and no dial is permitted; "
                    f"its web address /c/{marked[0][0]} is released for a new account"
                ),
                "engine_agent_routes": (
                    f"{counts['engine_routes_withdrawn']} voice-platform routing entr(ies) "
                    "withdrawn, so no further call reaching this account's agents is "
                    "recorded here; removing the agents at the voice platform and "
                    "releasing the telephone numbers are manual steps with those vendors"
                ),
                "calls": "phone numbers, recording pointer and summary cleared",
                "recordings": (
                    f"{counts['recordings_destroyed']} audio file(s) destroyed in object "
                    f"storage; {counts['recordings_within_trai_floor']} scheduled for "
                    f"destruction on expiry of the {RECORDING_FLOOR_DAYS}-day retention floor"
                ),
                "transcript_turns": "text and text_redacted replaced",
                # THE SAME ACCOUNT AS THE PER-SUBJECT CERTIFICATE GIVES. This path erases
                # the gap quotes on every page of calls (`_erase_tenant_calls`) and its
                # certificate reported the work NOWHERE: `knowledge_gap_quotes_erased` is
                # not in `tenant_erasure._SCOPE_COUNTS` and there was no sentence either,
                # so a client winding down was told less than had actually been done for
                # their callers.
                "knowledge_gaps": (
                    f"{counts['knowledge_gap_quotes_erased']} quoted caller question(s) "
                    "and the agent's replies to them removed from the knowledge-gap "
                    "records; the counts behind those records are kept"
                ),
                "handoff_attempts": (
                    f"{counts['handoff_briefs_erased']} handover brief(s): the reason "
                    "each caller was put through to a person and the summary of what had "
                    "been said were cleared; the record that the handover happened and "
                    "how it ended is kept"
                ),
                "call_extractions": "extracted field payload cleared",
                "leads": "phone anonymized, name and extracted fields cleared",
                "outbox_messages": (
                    f"{counts['outbox_messages_erased']} queued or undelivered background "
                    "job(s) belonging to this account deleted, including any dead letter "
                    "still holding a lead's details"
                ),
                "campaign_contacts": (
                    f"{counts['campaign_contacts_erased']} uploaded campaign contact "
                    "row(s): phone anonymized, name, pasted columns and dedupe hash "
                    "cleared, and the row set to dnc_blocked so no campaign can dial it"
                ),
                "scheduled_callbacks": (
                    f"{counts['scheduled_callbacks']} promised call-back(s): phone "
                    "anonymized, the note about what was wanted cleared, and any call "
                    "still to be placed called off"
                ),
                "webhook_deliveries": (
                    f"{counts['webhook_bodies_erased']} delivered CRM payload(s) deleted "
                    "from object storage and their references cleared"
                ),
                "engine_payloads": (
                    f"{counts['engine_payloads_erased']} archived raw engine payload(s) "
                    "deleted from object storage and their references cleared"
                ),
                "caller_chunks": erasure_sentence(caller_vectors),
                "copilot_memories": (
                    f"{counts['copilot_memories_erased']} in-app assistant memor(ies) "
                    "deleted: everything this account's staff asked the assistant, "
                    "everything it answered, and every fact it had learned about the "
                    "business"
                ),
                "copilot_conversation_turns": (
                    f"{counts['copilot_turns_erased']} in-app assistant conversation "
                    "turn(s) deleted: the chat panel's own history, on every device it "
                    "was open on"
                ),
                "copilot_uploads": (
                    f"{counts['copilot_uploads_erased']} file(s) attached to the in-app "
                    "assistant deleted, with their stored copies"
                ),
                "copilot_actions": (
                    f"{counts['copilot_actions_erased']} in-app assistant activity record(s), "
                    f"{counts['copilot_jobs_erased']} background task(s) and "
                    f"{counts['copilot_routines_erased']} routine(s) deleted"
                ),
                "copilot_answer_outcomes": (
                    f"{counts['copilot_answer_outcomes_erased']} in-app assistant answer "
                    "rating(s) and score record(s) deleted"
                ),
                "api_keys": (
                    f"{counts['api_keys_erased']} API key(s) deleted, with the log of "
                    "what they were used for"
                ),
                "usage_events": "retained — append-only ledger, carries no personal data",
                "consent_ledger": "retained — append-only proof that consent existed",
                "audit_log": "retained — append-only, and the record of this erasure",
                "dnc_list": "retained — removing a suppression would make people callable again",
                # NOT searched, unlike the per-subject path, and the difference is the
                # subject rather than an inconsistency: a §12 erasure has a phone number
                # to look for, and a tenant erasure has no subject to search this content
                # FOR. What reaches it here is the tenant's own `kb` retention policy,
                # which expires superseded versions on its own clock (D-179).
                "kb_sources": (
                    "not searched and not changed; superseded versions expire under this "
                    "account's kb retention policy"
                ),
                "memberships": "retained — client account data, and access ends with this erasure",
                # THE SECOND COPY, STATED AS WHAT IT IS RATHER THAN AS A PROOF. The
                # provider declares `deletion_proof=False` (§8.4: we cannot check their
                # delete), so the sentence says the request was made and accepted — not
                # that the removal was verified. A certificate that claimed more would be
                # exactly the overclaim the capability flag exists to refuse.
                "search_index": (
                    f"{counts['indexed_documents_purged']} document(s) of this account's "
                    "published knowledge withdrawn from the external search index, by a "
                    "delete scoped to this account and by the identifiers recorded when "
                    "each was written; the index publishes no way to verify a deletion, so "
                    "this records an accepted request rather than a confirmed removal"
                ),
            },
            "engine_deletion": "unconfirmed_pending_vendor_api",
        }
        # Every call's content the voice platform still holds for this client is asked
        # deleted, after this commits (D-798, the outbox job). The agent and knowledge-base
        # task below is a different object and still opens.
        queued = await queue_engine_content_deletion(session, tenant_id=tenant_id, call_ids=None)
        if queued:
            proof["actions"]["voice_platform"] = (
                f"{queued} call record(s) also held by the voice platform: "
                f"{VOICE_PLATFORM_TENANT_CONTENT_SENTENCE}"
            )
        # Every dial the platform has booked for this client and not rung is called off
        # after commit (the subject erasure's reason). After the outbox scrub, which deletes
        # every pending message of this tenant.
        dials_recalled = await enqueue_erasure_recall(session, tenant_id=tenant_id, call_ids=None)
        proof["actions"]["booked_dials"] = (
            f"{dials_recalled} booked call(s) not yet connected asked to be called off at "
            "the voice platform before they ring"
        )

        # THE OBLIGATIONS, RECORDED (D-433). No vendor call is made from here:
        # `_WITHDRAW_ROUTES_SQL` records why — a third-party round trip inside the one
        # transaction that must not half-commit would let a slow vendor roll back an
        # erasure. A task row is how an obligation survives a transaction boundary it must
        # not cross, and the ids each one quotes are what make it actionable rather than a
        # reminder.
        #
        # THE ENGINE: the agents and knowledge bases a THIRD-PARTY engine holds for this
        # client. A tenant erasure abandons those agents, so an agent-wide delete at that
        # vendor is the right instrument here even where it is useless for one data
        # principal. The knowledge bases are quoted beside the agents (D-519) because an
        # engine may hold them as account-level objects an agent delete does not reach,
        # and their handles are the only thing that can find this client's documents in a
        # shared account. Both are read from the route tables, which are globally readable
        # and OUTLIVE our own rows, so this works for a tenant whose sources a retention
        # sweep has already deleted. Rows our own runtime wrote are left out: they name
        # rows in this database, which the arms above have already reached.
        #
        # On ThinnestAI the task is not a written request (D-922): the platform deletes an
        # agent with its knowledge, a contact and a customer workspace on request, so
        # `erase_tenant_at_engine` does it after this commits and confirms the task.
        own_engines = sorted(OWN_RUNTIME_ENGINES | MANUAL_ERASURE_ENGINES)
        by_hand = manual_erasure_refs(
            str(ref)
            for ref in (
                await session.execute(
                    text(
                        "SELECT DISTINCT engine_agent_ref FROM engine_agent_routes "
                        "WHERE tenant_id = :tid AND engine_agent_ref IS NOT NULL ORDER BY 1"
                    ),
                    {"tid": tenant_id},
                )
            ).scalars()
        )
        engine_refs = [
            str(ref)
            for ref in (
                await session.execute(
                    text(
                        "SELECT engine_agent_ref FROM engine_agent_routes "
                        "WHERE tenant_id = :tid AND engine_agent_ref IS NOT NULL "
                        "  AND engine <> ALL(:own) "
                        "UNION "
                        "SELECT engine_kb_ref FROM engine_kb_routes "
                        "WHERE tenant_id = :tid AND engine <> ALL(:own) "
                        "ORDER BY 1"
                    ),
                    {"tid": tenant_id, "own": own_engines},
                )
            )
            .scalars()
            .all()
        ]
        if deletes_call_content():
            if await queue_engine_tenant_erasure(
                session, tenant_id=tenant_id, request_id=request_id, parties=developer_parties
            ):
                proof["engine_deletion"] = VOICE_PLATFORM_ACCOUNT_DELETION
                proof["actions"]["voice_platform_account"] = VOICE_PLATFORM_ACCOUNT_SENTENCE
                proof["actions"]["engine_agent_routes"] = (
                    f"{counts['engine_routes_withdrawn']} voice-platform routing entr(ies) "
                    "withdrawn, so no further call reaching this account's agents is "
                    "recorded here; the agents themselves are deleted at the voice platform "
                    "after this erasure"
                )
        elif engine_refs:
            await open_tasks_for_request(
                session,
                tenant_id=tenant_id,
                request_ref=request_id,
                request_kind="tenant",
                subject_ref=None,
                vendor_refs=engine_refs,
                processors=("voice_engine",),
            )
        if by_hand:
            # The agents, not each call: deleting an agent there takes every call it ran.
            await open_tasks_for_request(
                session,
                tenant_id=tenant_id,
                request_ref=request_id,
                request_kind="tenant",
                subject_ref=None,
                vendor_refs=by_hand,
                processors=("voice_engine_manual",),
            )
            proof["engine_deletion"] = "unconfirmed_pending_vendor_api"
            await _owe_erasure_letter(session, tenant_id=tenant_id, request_id=request_id)
            proof["actions"]["voice_platform_by_hand"] = (
                f"{len(by_hand)} agent(s) and every call they ran also held by a voice platform: "
                "not confirmed deleted yet; a person asks for it and records the answer on the "
                "erasure task"
            )
        # OUR FORMER CARRIER (before D-763): every call it connected for this client, by its
        # own id. `carrier_call_id` is never cleared by an erasure arm, so it is still here.
        carrier_call_ids = [
            str(ref)
            for ref in (
                await session.execute(
                    # The carrier's recording ids too (D-668), for the written request.
                    text(
                        "SELECT carrier_call_id FROM calls "
                        "WHERE tenant_id = :tid AND carrier_call_id IS NOT NULL "
                        "UNION SELECT carrier_recording_id FROM calls "
                        "WHERE tenant_id = :tid AND carrier_recording_id IS NOT NULL ORDER BY 1"
                    ),
                    {"tid": tenant_id},
                )
            )
            .scalars()
            .all()
        ]
        # THE PHONE COMPANY THAT CHECKED THE BUSINESS (D-1117) holds its certificates and the
        # application made with them. An application backs the number until that is given back,
        # so a person asks for it once the numbers are gone.
        applications = (
            (
                await session.execute(
                    text(
                        "WITH gone AS (DELETE FROM number_applications WHERE tenant_id = :tid "
                        "RETURNING vendor_ref), task AS (DELETE FROM new_number_tasks "
                        "WHERE tenant_id = :tid) SELECT vendor_ref FROM gone"
                    ),
                    {"tid": tenant_id},
                )
            )
            .scalars()
            .all()
        )
        application_refs = [str(ref) for ref in applications if quotable_ref(ref)]
        if carrier_call_ids or applications:
            await open_tasks_for_request(
                session,
                tenant_id=tenant_id,
                request_ref=request_id,
                request_kind="tenant",
                subject_ref=None,
                vendor_refs=carrier_call_ids + application_refs,
                processors=("telephony",),
            )
        if applications:
            proof["actions"]["phone_company_documents"] = (
                "the business documents filed to rent a phone number in this account's name: not "
                "confirmed deleted yet; a person asks the phone company for it and records the "
                "answer on the erasure task"
            )
        # SPEECH AND LANGUAGE: whenever this client had a call at all, whichever engine
        # ran it — our own runtime sends the same audio and turns to the same two vendors.
        # They quote nothing: neither keys its records on an id we hold, and the request
        # is "delete what you hold for this customer of ours". Ending an engagement is the
        # one moment that letter is both meaningful and answerable.
        if engine_refs or by_hand or carrier_call_ids or counts["calls_erased"]:
            await open_tasks_for_request(
                session,
                tenant_id=tenant_id,
                request_ref=request_id,
                request_kind="tenant",
                subject_ref=None,
                vendor_refs=[],
                processors=("speech", "llm"),
            )
        await session.execute(
            text(
                "UPDATE tenant_erasure_requests SET completed_at = now(), "
                "proof = CAST(:proof AS jsonb) WHERE id = :rid"
            ),
            {"rid": request_id, "proof": json.dumps(proof)},
        )

    log.info(
        "tenant_erased",
        extra={
            "tenant_id": str(tenant_id),
            "request_id": str(request_id),
            "calls": counts["calls_erased"],
            "leads": counts["leads_erased"],
        },
    )
    return (
        f"tenant erased calls={counts['calls_erased']} leads={counts['leads_erased']} "
        f"turns={counts['transcript_turns_erased']} "
        f"bodies={counts['webhook_bodies_erased']} "
        f"payloads={counts['engine_payloads_erased']} "
        f"recordings={counts['recordings_destroyed']} "
        f"floor_recordings={counts['recordings_within_trai_floor']} "
        f"campaign_contacts={counts['campaign_contacts_erased']} "
        f"callbacks={counts['scheduled_callbacks']} "
        f"handoff_briefs={counts['handoff_briefs_erased']} "
        f"outbox={counts['outbox_messages_erased']} "
        f"caller_vectors={counts['caller_vectors_erased']} "
        f"caller_memories={counts['caller_memories_erased']}"
    )


# --- the two infra tables the tenant sweep structurally cannot reach ----------
#
# `outbox_messages` and `webhook_inbox_events` have no `tenant_id` — deliberately, they
# are infra tables (`ops/routes.py` states that contract) — so every arm above is blind
# to them, and until this job nothing anywhere deleted a row from either (P6.7).
#
# THAT IS TWO PROBLEMS, AND THE QUIETER ONE IS THE COMPLIANCE ONE. The performance half
# is what the finding named: four "have we already promised this?" probes scanning a
# permanently-growing table. Those probes are gone (`enqueue_outbox_once`,
# `calls.crm_notified_at`), which fixes the scan and not the growth. The half nothing
# else addresses is that `outbox_messages.payload` carries a lead's name, phone number
# and call summary — `reliability/service.py` says so where it explains why the DLQ
# endpoint publishes counts only — so an unbounded outbox is an unbounded copy of tenant
# personal data sitting OUTSIDE every retention policy a tenant can set.
#
# ⚠ **THE ERASURE HALF OF THAT SENTENCE IS NO LONGER TRUE AND USED TO READ "and outside
# the DPDP erasure path, which walks tenant-scoped tables".** Both erasures now reach this
# table by the tenant id INSIDE the payload — `_erase_outbox_messages` — so a §12 request
# deletes the messages naming that person and an offboarding empties the account's queue.
# What is still true is the RETENTION half, and it is the residue this comment now names:
# the prune below only ever removes `published` rows, so a DEAD LETTER holding a lead is
# forgotten by no clock at all. That is a deliberate operator contract (a `failed` row is
# what a replay comes from) rather than an oversight, and it is why the erasure arm had to
# exist: without a clock, the erasure is the only thing that can reach those rows.
#
# WHAT IS NEVER PRUNED, and both exclusions matter more than the floor:
#
#   * `status <> 'published'` outbox rows. A `failed` row IS the DLQ an operator replays
#     from (`ops/routes.py`'s replay endpoint), and a `pending` one is work not yet done.
#     Deleting either would be losing the side effect rather than forgetting a completed
#     one.
#   * `status <> 'processed'` inbox rows. A `failed` row is what the client's own ingest
#     activity screen offers a re-drive from, and a `processing` one may still be in
#     flight. Only a processed event — whose whole remaining value is deduping a
#     re-delivery — is prunable.
#
# THE FLOOR IS 90 DAYS, and the number is chosen against the longest thing that still
# reads these rows, not picked for roundness:
#
#   * the poller's re-drive window is 30 MINUTES (`reconcile_executions`), four orders of
#     magnitude below it — and after this release the poller no longer reads the outbox
#     at all, because `calls.crm_notified_at` replaced its containment probe;
#   * the inbox row's job is to answer "have I seen this event id before"; no engine
#     re-delivers on a 90-day horizon;
#   * an invoice is issued monthly and disputed within the month, so 90 days spans the
#     longest window in which someone asks "was this delivery actually made";
#   * and it matches `RECORDING_FLOOR_DAYS`, so the two never-tenant-scoped floors in
#     this file are one number rather than two somebody has to reconcile.
RELIABILITY_PRUNE_AFTER = timedelta(days=RECORDING_FLOOR_DAYS)

_PRUNE_OUTBOX_SQL = """
DELETE FROM outbox_messages WHERE id IN (
    SELECT id FROM outbox_messages
    WHERE status = 'published' AND created_at < :cutoff
    ORDER BY created_at LIMIT :batch
)
"""

_PRUNE_INBOX_SQL = """
DELETE FROM webhook_inbox_events WHERE id IN (
    SELECT id FROM webhook_inbox_events
    WHERE status = 'processed' AND created_at < :cutoff
    ORDER BY created_at LIMIT :batch
)
"""


#: Alarm episodes that have been CLOSED for the same floor. An episode is closed by
#: `workers/alerts.sweep_alert_clears` once the condition has been quiet for an hour, and
#: from then on it is history — read on `/admin/ops/alerts` while somebody is still asking
#: "what happened last week", and re-derivable after that from the ERROR log lines
#: `alert()` writes first and unconditionally. AN OPEN EPISODE IS NEVER PRUNED whatever its
#: age, and that is not an oversight: `cleared_at IS NULL` means the condition is still
#: happening, and the partial unique index that keeps at most one open episode per code
#: makes deleting one equivalent to letting the next occurrence re-mail a condition nobody
#: fixed. The same shape as the `status <> 'published'` and `status <> 'processed'`
#: exclusions above — a row that still has a job to do is not old, it is outstanding.
_PRUNE_ALERTS_SQL = """
DELETE FROM platform_alerts WHERE id IN (
    SELECT id FROM platform_alerts
    WHERE cleared_at IS NOT NULL AND cleared_at < :cutoff
    ORDER BY cleared_at LIMIT :batch
)
"""


async def prune_reliability_tables(ctx: dict[str, Any]) -> str:
    """Nightly. Forget the completed infra rows nobody can reach any more (P6.7).

    THREE TABLES SINCE D-591: the outbox, the inbox and `platform_alerts`. The third is
    here rather than in a retention sweep of its own for this function's founding reason —
    it is a platform table with no `tenant_id` to sweep inside, on the same floor, in the
    same untenanted session. A second nightly job for one `DELETE` would be the second way
    of doing one thing that the quality bar refuses.

    Runs in an `untenanted_session` and not a tenant one: neither table has a
    `tenant_id`, so there is no tenant to be inside, and the RLS-exempt read this needs
    is a whole-table one by construction. It writes no tenant-scoped table.

    Batched through `_sweep_in_batches` — the same loop, the same budget and the same
    "deferred" answer as every arm above, so a night that hits the ceiling says so and
    the next night continues rather than one statement locking a large table for minutes.

    Counts only in the log line (hard rule 6): these rows quote leads.
    """
    cutoff = datetime.now(UTC) - RELIABILITY_PRUNE_AFTER
    async with untenanted_session() as session:
        outbox, outbox_deferred = await _sweep_in_batches(
            session, _PRUNE_OUTBOX_SQL, {"cutoff": cutoff}
        )
        inbox, inbox_deferred = await _sweep_in_batches(
            session, _PRUNE_INBOX_SQL, {"cutoff": cutoff}
        )
        alerts, alerts_deferred = await _sweep_in_batches(
            session, _PRUNE_ALERTS_SQL, {"cutoff": cutoff}
        )
    totals = {
        "outbox_pruned": outbox,
        "inbox_pruned": inbox,
        "alerts_pruned": alerts,
        "deferred": int(outbox_deferred or inbox_deferred or alerts_deferred),
    }
    log.info("reliability_prune", extra=totals)
    return json.dumps(totals)


__all__ = [
    "ANONYMIZED_PHONE",
    "CALLER_MEMORY_KEY",
    "CALLER_VECTOR_KEY",
    "DERIVED_COPIES",
    "DESTROYED_COUNT_KEY",
    "FLOOR_COUNT_KEY",
    "HOLD_UNTIL_KEY",
    "KB_MATCH_KEY",
    "RECALLED_DIALS_KEY",
    "RECORDING_FLOOR_DAYS",
    "REDACTED_MARK",
    "RELIABILITY_PRUNE_AFTER",
    "SWEEP_BATCH_ROWS",
    "TENANT_ERASURE_BATCH",
    "TENANT_ROW_BUDGET",
    "UNIDENTIFIED_COUNT_KEY",
    "apply_retention",
    "execute_deletion_request",
    "execute_tenant_erasure",
    "prune_reliability_tables",
    "sweep_tenant",
    "sweep_tenants",
]
