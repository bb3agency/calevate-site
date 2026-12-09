"""DPDP data-subject ACCESS / PORTABILITY export (SEC-COMP §4).

The twin of `apps/workers/retention.execute_deletion_request`. Erasure answers "forget
me"; this answers the question that arrives far more often — "what do you hold about
me?". DPDP §11 gives the data principal both rights, and a system that can only delete
is a system that can only ever say *no* to the more common request.

The shape is the same at both ends: locate everything keyed to one phone number across
calls, transcript turns, leads and the consent ledger, and produce ONE document. Where
erasure emits a proof that deliberately contains no personal data, this emits the
personal data itself — so every judgement below is about what may leave the building.

**Whose data is it?** — three decisions, each of which could have gone the other way:

1. **Transcripts are the REDACTED view (`text_redacted`), never raw `text`.** A subject
   access request entitles the subject to *their* personal data, not to everyone
   else's. A transcript is a recording of a conversation, and a caller who reads out a
   relative's number, a doctor's name or an account belonging to someone else has put a
   THIRD PARTY's personal data into our store. Handing the raw column over would
   disclose that third party's data to a stranger, on the strength of a request the
   third party never made — a fresh breach committed in the course of honouring a
   right. Hard rule 5 already makes `text_redacted` the default in every API response
   and puts raw text behind a role check plus an audit write; that default is not
   relaxed here, it is *reinforced*, because this is the one response that leaves the
   client's own screen and travels to an outsider. SEC-COMP §4 says it directly:
   redaction runs BEFORE any transcript leaves our system.

2. **Recordings are reported as a boolean, never as a URL.** `recording_available`
   tells the subject that an audio copy exists — which is the fact they are entitled to
   know, and the fact they need in order to ask for it. A presigned URL embedded in a
   JSON blob is a bearer credential: this document gets emailed, forwarded, and
   attached to a ticket, and every hop carries a working link to the audio with it. The
   client fetches recordings through `GET /v1/calls/{id}/recording`, which is
   role-checked, short-lived and audited per fetch; nothing about a subject access
   request justifies inventing a second, unaudited path to the same bytes.

3. **The queried number appears UNMASKED; every other phone-shaped value does not.**
   Masking the very identifier the subject asked about produces a document that cannot
   be checked ("is this really about me?") and cannot be acted on — a subject access
   response reading `••••••11` is a refusal wearing a disclosure's clothes. The subject
   already knows their own number; it is the key to the query, not a revelation. That
   argument covers exactly one number, so `summary` — free prose a model wrote about
   the conversation, with no schema constraining what can appear in it — has any OTHER
   phone-shaped digit run masked before it ships (`mask_foreign_numbers`). The lead's
   extracted `data` is deliberately NOT put through the same filter: those fields exist
   because the client defined an extraction schema describing THIS caller, so masking
   them would corrupt the very answer being requested.

Timestamps are ISO-8601 strings rather than datetimes: the document is meant to be
serialized to a file and handed over, and "portable" means readable without our code.

Nothing here filters on `tenant_id` in SQL — the session's transaction carries
`app.tenant_id` and RLS is doing the isolation (hard rule 1), exactly as
`apps/api/crm/service.py` explains. `tenant_id` is taken as an argument so the caller's
scope is explicit at the call site and can be logged.

One consequence worth stating: a number that has already been through
`execute_deletion_request` yields an EMPTY document, because erasure nulls the very
columns this locates by. Erase-then-access returning nothing is the correct answer, and
the two halves agreeing on `subject_ref()` is what lets an auditor line them up.
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from calevate_shared.extraction import ascii_digits
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.compliance.caller_ref import caller_refs
from apps.api.core.logging import get_logger
from apps.api.crm.schemas import insights_out

log = get_logger(__name__)

# A turn whose `text_redacted` is NULL has not been through the redaction pass yet
# (workers step 2). Falling back to raw `text` would be a hard-rule-5 violation, and
# emitting an empty string would tell the subject a turn was silent when it was not —
# so the document says plainly that this turn is not yet releasable.
REDACTION_PENDING = "[redaction pending]"
FOREIGN_NUMBER_MARK = "[number]"

# Same shape as core.logging._PHONE_RE: 8+ digits with optional +, spaces or dashes.
# Bounded on the right so a run of separators cannot swallow a whole paragraph.
_DIGIT_RUN = re.compile(r"\+?\d[\d\s-]{6,18}\d")
_MIN_PHONE_DIGITS = 8


def subject_ref(phone_e164: str) -> str:
    """A stable handle for one data subject. **NOT non-reversible — see below.**

    Deliberately the same construction as the erasure proof's `subject_hash`
    (`apps/workers/retention._hash`): an access request and an erasure request for the
    same person must be correlatable in `audit_log` and in the proof archive, and the
    only way to do that without either record carrying the number is for both to derive
    the same reference from it (hard rule 6).

    ⚠ **THIS DOCSTRING SAID "non-reversible" AND THAT WAS FALSE.** The tree contradicted
    itself: `retention.py`'s `_CAMPAIGN_CONTACT_ERASE_SQL` says of the IDENTICAL
    construction that it is "unsalted, and Indian mobile E.164 is a ~10^9 space anyone
    can enumerate in seconds, so leaving it is leaving the number in a form that
    reverses" — which is why erasure cleared `dedupe_hash` while it existed and why
    `a3f7d21c8b45` has since dropped the column outright. Both claims were in the
    repository and only one can be true. Enumerating a billion candidates and comparing
    digests is seconds of work, so this value must be treated as PSEUDONYMOUS, never as
    anonymous: it is a pointer to a person that a determined reader can resolve.

    **THE CONSTRUCTION IS DELIBERATELY UNCHANGED, and the reason is the paragraph above
    it.** Salting or keying this would break the correlation it exists to provide — proofs
    already archived carry the unkeyed value, and an access request must still match an
    erasure performed last year. What changes is what may be BUILT on it: a tombstone on
    a call whose data is already gone is a reasonable place for a pseudonymous ref, and a
    durable profile is not. `compliance/caller_ref.py` is the keyed construction for
    anything that outlives the call, and it takes the tenant into the input as well —
    this one does not, so the same person calling two of our clients carries an identical
    ref in both, which is a correlation RLS does not prevent in a dump or a backup.
    """
    return hashlib.sha256(phone_e164.encode()).hexdigest()[:32]


def _digits(value: str) -> str:
    # ASCII whatever the script, so the subject's number written in Telugu digits is
    # still recognised as theirs.
    return ascii_digits(value)


def mask_foreign_numbers(value: str | None, *, subject_phone: str) -> str | None:
    """Mask phone-shaped digit runs that are NOT the subject's own number.

    Applied to model-written prose (`calls.summary`) on its way out. The subject's own
    number survives because this document is addressed to them; anyone else's does not,
    because they did not ask for anything.
    """
    if not value:
        return value
    subject = _digits(subject_phone)
    national = subject[-10:]

    def _replace(match: re.Match[str]) -> str:
        found = _digits(match.group(0))
        if len(found) < _MIN_PHONE_DIGITS:
            return match.group(0)
        # `+919876500011`, `919876500011` and `9876500011` are all the same person.
        if found.endswith(national) or subject.endswith(found):
            return match.group(0)
        return FOREIGN_NUMBER_MARK

    return _DIGIT_RUN.sub(_replace, value)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _insights(value: object, *, subject_phone: str) -> dict[str, Any] | None:
    """A stored `calls.insights` as the call screen reads it, with the caller's quoted words
    masked like a summary."""
    read = insights_out(value)
    if read is None:
        return None
    document = read.model_dump(mode="json")
    for note in (*document["objections"], *document["issues"]):
        note["text"] = mask_foreign_numbers(note["text"], subject_phone=subject_phone) or ""
    if document["next_step"] is not None:
        step = document["next_step"]
        step["note"] = mask_foreign_numbers(step["note"], subject_phone=subject_phone) or ""
    return document


def _lead_record(row: Any) -> dict[str, Any]:
    return {
        "id": str(row[0]),
        # The subject's own number, unmasked — see decision 3 in the module docstring.
        "phone_e164": row[1],
        "name": row[2],
        "status": row[3],
        "source": row[4],
        # Schema-driven extraction fields (TRD §7). Left verbatim: the client defined
        # these fields to describe THIS caller, so they are the subject's own data.
        "data": row[5] or {},
        "schema_version": row[6],
        "call_count": row[7],
        "is_repeat_caller": bool(row[8]),
        "created_at": _iso(row[9]),
        "updated_at": _iso(row[10]),
    }


# Every erasure this tenant has completed for this subject, and whatever audio those
# erasures are still lawfully holding.
#
# KEYED ON `subject_ref`, NOT ON THE NUMBER, and that is the whole reason this query
# exists rather than a join onto `calls`. A completed erasure nulls `from_e164`,
# `to_e164` AND `deletion_requests.phone_e164` in the same statements that create the
# holds, so after it runs NOTHING in this database can be matched to the person by their
# number — every other query in this module returns empty, and the document says "we hold
# nothing about you". That is false while an under-floor recording is still in the bucket
# on a schedule (`recording_erasure_holds`, migration 9c1d3e7a05f4), and a §11 access
# answer that under-reports is the same defect as one that over-reports.
#
# The hash is what survives, by design (D-44): `subject_ref(phone)` is computable from the
# number the requester just supplied and from nothing else, so this discloses to someone
# who already has the number and to no one else.
#
# The holds are reached THROUGH the request rather than by call id, for the same reason:
# the calls no longer name the subject either.
_ERASURE_SQL = """
SELECT d.completed_at,
       count(h.id) FILTER (WHERE h.erased_at IS NULL) AS pending,
       max(h.erase_after) FILTER (WHERE h.erased_at IS NULL) AS last_erase_after
FROM deletion_requests d
LEFT JOIN recording_erasure_holds h ON h.request_id = d.id
WHERE d.subject_ref = :ref AND d.completed_at IS NOT NULL
GROUP BY d.id, d.completed_at
ORDER BY d.completed_at DESC
LIMIT 1
"""


async def _erasure_summary(session: AsyncSession, *, phone_e164: str) -> dict[str, Any] | None:
    """The most recent completed erasure for this subject, or None if there is none.

    `None` and "an erasure with nothing outstanding" are different answers and are not
    merged: the first means nobody has asked, the second means somebody did and it is
    finished. A client reading this to answer a data principal needs to be able to tell
    those apart without reading a count.
    """
    row = (await session.execute(text(_ERASURE_SQL), {"ref": subject_ref(phone_e164)})).first()
    if row is None:
        return None
    return {
        "completed_at": _iso(row[0]),
        # Audio this erasure could not lawfully destroy when it ran and has not destroyed
        # yet. Zero means the erasure is complete down to the bytes.
        "recordings_pending_destruction": int(row[1] or 0),
        # The day the last of it goes. Null when nothing is outstanding.
        "recordings_destroyed_by": _iso(row[2]),
    }


def subject_calls_where(alias: str = "") -> str:
    """The calls a number is the person on the other end of, as one SQL predicate over
    `:phone`. The erasure and the export share it, so the two reach the same calls.

    A forwarded call that showed the business's own number (`caller_id_hidden`, D-746) is
    not matched by that `from_e164`: it reaches its caller only through their lead. And a
    number the account has held with us (`phone_numbers`, released rows too) is matched only
    as the call's other party, inbound from it or outbound to it: as `to_e164` of an inbound
    call or `from_e164` of a placed one it was the business's line, on every caller's call.
    A released number is accepted because it may be a person's now.
    """
    c = f"{alias}." if alias else ""
    held = "EXISTS (SELECT 1 FROM phone_numbers held WHERE held.e164 = :phone)"
    return (
        f"(({c}from_e164 = :phone AND NOT {c}caller_id_hidden "
        f"AND ({c}direction = 'inbound' OR NOT {held})) "
        f"OR ({c}to_e164 = :phone AND ({c}direction <> 'inbound' OR NOT {held})))"
    )


async def build_subject_export(
    session: AsyncSession, *, tenant_id: UUID, phone_e164: str
) -> dict[str, Any]:
    """Everything this tenant holds keyed to `phone_e164`, in portable form.

    A number we hold nothing about is NOT an error: it returns the same document with
    `lead: None` and empty lists. "We hold no data about you" is a complete, valid and
    legally meaningful answer to a subject access request — a 404 would tell the
    requester that their request failed, which is a different and untrue statement.
    """
    call_rows = (
        await session.execute(
            text(
                "SELECT c.id, c.direction, c.started_at, c.duration_s, c.outcome_tag, "
                "c.summary, (c.recording_url IS NOT NULL), c.summary_local, c.headline, "
                "c.next_step, c.goal_reason, c.insights, ce.data, ce.unlisted FROM calls c "
                "LEFT JOIN call_extractions ce ON ce.call_id = c.id "
                # A forwarded call that showed the business's own number (`caller_id_hidden`,
                # D-746) carries that number in `from_e164`, so it is not matched by it: the
                # conversation is the forwarded caller's, and the number shown is the
                # business's (often the owner's own mobile). It reaches its caller only
                # through the lead filed under the number they gave, as the erasure finds it.
                f"WHERE {subject_calls_where('c')} "
                "OR c.lead_id IN (SELECT l.id FROM leads l WHERE l.phone_e164 = :phone "
                "AND l.deleted_at IS NULL) "
                "ORDER BY c.started_at ASC NULLS LAST, c.id ASC"
            ),
            {"phone": phone_e164},
        )
    ).all()

    calls: list[dict[str, Any]] = [
        {
            "call_id": str(row[0]),
            "direction": row[1],
            "started_at": _iso(row[2]),
            "duration_s": row[3],
            "outcome_tag": row[4],
            "summary": mask_foreign_numbers(row[5], subject_phone=phone_e164),
            # The same summary in the call's language and the two one-liners: model prose
            # about the subject's call, so it is theirs to read, masked the same way.
            "summary_local": mask_foreign_numbers(row[7], subject_phone=phone_e164),
            "headline": mask_foreign_numbers(row[8], subject_phone=phone_e164),
            "next_step": mask_foreign_numbers(row[9], subject_phone=phone_e164),
            # A boolean, not a link (decision 2). The audited recording endpoint is the
            # only way to the bytes.
            "recording_available": bool(row[6]),
            # What §12 empties on each call beside the summary, and what the client's call
            # screen shows: why the call did or did not reach its goal, the caller's
            # objections and problems in their own words, and the details captured on THIS
            # call. The lead carries only the latest value of each detail, so an address
            # given on an earlier call and since replaced lives here and nowhere else.
            "goal_reason": mask_foreign_numbers(row[10], subject_phone=phone_e164),
            "insights": _insights(row[11], subject_phone=phone_e164),
            # Verbatim, like `lead.data` (decision 3): fields the client defined to
            # describe this caller.
            "captured": row[12] or {},
            # The caller's own words for a choice field none of its options matched.
            "said": {
                str(key): mask_foreign_numbers(str(value), subject_phone=phone_e164) or ""
                for key, value in (row[13] or {}).items()
            },
        }
        for row in call_rows
    ]

    transcripts: list[dict[str, Any]] = []
    turn_total = 0
    call_ids = [row[0] for row in call_rows]
    if call_ids:
        turn_rows = (
            await session.execute(
                text(
                    # `text_redacted`, never `text` (decision 1). The raw column is not
                    # even named in this query, so it cannot leak through a later edit.
                    "SELECT call_id, idx, speaker, text_redacted FROM transcript_turns "
                    "WHERE call_id = ANY(:ids) ORDER BY call_id, idx"
                ),
                {"ids": call_ids},
            )
        ).all()
        turn_total = len(turn_rows)
        grouped: dict[str, list[dict[str, Any]]] = {str(call_id): [] for call_id in call_ids}
        for call_id, idx, speaker, redacted in turn_rows:
            grouped[str(call_id)].append(
                {
                    "idx": int(idx),
                    "speaker": speaker,
                    "text": REDACTION_PENDING if redacted is None else redacted,
                }
            )
        transcripts = [
            {"call_id": call_id, "turns": turns} for call_id, turns in grouped.items() if turns
        ]

    lead_rows = (
        await session.execute(
            text(
                "SELECT id, phone_e164, name, status, source, data, schema_version, "
                "call_count, is_repeat_caller, created_at, updated_at FROM leads "
                "WHERE phone_e164 = :phone AND deleted_at IS NULL ORDER BY updated_at DESC"
            ),
            {"phone": phone_e164},
        )
    ).all()
    # `leads` is unique on (tenant_id, phone_e164, agent_id), so a tenant running more
    # than one agent can hold several rows for one person. `lead` is the most recently
    # updated one, the record the client works; `leads` is every row, newest first,
    # because each holds its own name and captured details and an access answer that
    # reported the others only as a count withheld them.
    leads = [_lead_record(row) for row in lead_rows]
    lead = leads[0] if leads else None

    consent_rows = (
        await session.execute(
            text(
                "SELECT call_id, purpose, status, captured_at, (evidence IS NOT NULL) "
                "FROM consent_ledger WHERE phone_e164 = :phone ORDER BY captured_at ASC"
            ),
            {"phone": phone_e164},
        )
    ).all()
    consent: list[dict[str, Any]] = [
        {
            "call_id": str(row[0]) if row[0] is not None else None,
            "purpose": row[1],
            "status": row[2],
            "captured_at": _iso(row[3]),
            # `evidence` is a transcript SPAN — raw text by construction. The subject is
            # told that evidence was captured, on the same reasoning as the recording
            # boolean; the span itself stays behind the audited raw-transcript path.
            "evidence_recorded": bool(row[4]),
        }
        for row in consent_rows
    ]

    # THE SUPPRESSION STATE, which this document omitted entirely.
    #
    # `/legal/privacy` §3 lists the do-not-call entry among the data held about a caller,
    # so leaving it out made the export incomplete against our own published notice — and
    # it is the single fact a complainant most often wants confirmed ("you said you would
    # stop; did you record it?"). The three columns are the three things that answer it:
    # WHICH list (a `global` platform suppression outranks the tenant's own, exactly as
    # `dnc.check_number` ranks them), WHY it is there, and WHEN it was added.
    #
    # A GLOBAL ROW IS INCLUDED, and deliberately, even though it is not this tenant's:
    # the subject is asking what is held about THEM, and "you are suppressed platform-wide
    # and this account cannot lift it" is a truthful and material answer. RLS already
    # permits the read (`DncEntry`'s asymmetric policy — a tenant must be able to see a
    # global entry or it would dial a number it may not).
    # No `tenant_id` predicate, like every other statement here: RLS is the isolation
    # (hard rule 1), and `DncEntry`'s policy deliberately lets a tenant session see the
    # global rows as well as its own.
    dnc_row = (
        await session.execute(
            text(
                "SELECT scope, source, added_at FROM dnc_list WHERE phone_e164 = :phone "
                "ORDER BY (scope = 'global') DESC LIMIT 1"
            ),
            {"phone": phone_e164},
        )
    ).first()
    # `suppressed: False` rather than a missing key: "we hold no suppression for you" is
    # an answer to the question, and an absent field reads as one nobody asked.
    do_not_call: dict[str, Any] = {
        "suppressed": dnc_row is not None,
        "scope": str(dnc_row[0]) if dnc_row is not None else None,
        "source": str(dnc_row[1]) if dnc_row is not None and dnc_row[1] is not None else None,
        "added_at": _iso(dnc_row[2]) if dnc_row is not None else None,
    }

    # THE UPLOADED LIST, which this document omitted — and the omission was worst for the
    # people least likely to know we hold anything.
    #
    # §12 ERASES `campaign_contacts` (`retention._CAMPAIGN_CONTACT_ERASE_SQL`) and §11
    # reported it nowhere, so somebody whose number a client uploaded and who NEVER CALLED
    # was told "we hold no data about you". That sentence was false, and it was false in
    # the one direction that matters: a person on an outbound list has had no contact with
    # us through which to learn otherwise. The DNC entry was added to this document on
    # exactly this argument.
    #
    # `custom` IS NOT DISCLOSED, and that is not an omission. It holds whatever columns the
    # client uploaded — merge variables for the script — so it is the client's own data
    # about the person, in shapes we do not model and cannot promise to render safely
    # (hard rule 6: this is a disclosure, not a dump). `has_custom_fields` tells the subject
    # such data exists so they can ask for it specifically, which is the honest halfway
    # house and the same shape as `recording_available` and `evidence_recorded` above.
    contact_rows = (
        await session.execute(
            text(
                "SELECT c.id, ca.name, c.status, c.attempts, c.last_attempt_at, "
                "(c.custom IS NOT NULL AND c.custom <> '{}'::jsonb), c.created_at "
                "FROM campaign_contacts c JOIN campaigns ca ON ca.id = c.campaign_id "
                "WHERE c.phone_e164 = :phone ORDER BY c.created_at ASC, c.id ASC"
            ),
            {"phone": phone_e164},
        )
    ).all()
    campaign_contacts: list[dict[str, Any]] = [
        {
            "campaign_name": str(row[1]),
            "status": str(row[2]),
            "attempts": int(row[3]),
            "last_attempt_at": _iso(row[4]),
            "has_custom_fields": bool(row[5]),
            "added_at": _iso(row[6]),
        }
        for row in contact_rows
    ]

    # WHAT AN AGENT REMEMBERS ABOUT THIS PERSON BETWEEN CALLS (D-506/D-507).
    #
    # Keyed on `caller_refs`, which returns EVERY KEK generation newest-first, so a key
    # rotation cannot hide a row from a §11 request any more than it can from a §12 one —
    # the reason that function returns a tuple at all.
    #
    # The FACT ITSELF is disclosed, unlike the client's `custom` above, because it is not
    # the client's data about the person: it is OUR distilled sentence about them, written
    # by us, and a subject access request is precisely the instrument for seeing what a
    # company has written down about you. Scrubbed rows are excluded — an erased memory is
    # gone, and listing an empty string would imply we still hold something.
    #
    # Written before D-973 retired our own notes, only for agents whose client switched
    # caller memory on (`agents.caller_memory_enabled`, default false), so this list is
    # empty on most accounts and gains no rows; it is read until the drop migration.
    memory_rows = (
        await session.execute(
            text(
                "SELECT fact, occurred_at FROM caller_memories "
                "WHERE subject_ref = ANY(:refs) AND scrubbed_at IS NULL "
                "ORDER BY occurred_at ASC"
            ),
            {"refs": list(caller_refs(tenant_id, phone_e164))},
        )
    ).all()
    remembered: list[dict[str, Any]] = [
        {"fact": str(row[0]), "occurred_at": _iso(row[1])} for row in memory_rows
    ]

    # THE CALL-BACKS PROMISED TO THIS PERSON. §12 erases `scheduled_callbacks` (the number
    # and the note, `workers/retention.DERIVED_COPIES`) and §11 reported it nowhere, so a
    # caller who asked to be rung back was told we held no such promise. The note is the
    # agent's one-line paraphrase of what they wanted — model prose about their call, so
    # it is disclosed like the call summary and masked the same way.
    callback_rows = (
        await session.execute(
            text(
                "SELECT booked_at, requested_at, status, settled_at, note "
                "FROM scheduled_callbacks WHERE phone_e164 = :phone "
                "ORDER BY booked_at ASC, id ASC"
            ),
            {"phone": phone_e164},
        )
    ).all()
    callbacks: list[dict[str, Any]] = [
        {
            "booked_at": _iso(row[0]),
            "requested_at": _iso(row[1]),
            "status": str(row[2]),
            "settled_at": _iso(row[3]),
            "note": mask_foreign_numbers(row[4], subject_phone=phone_e164),
        }
        for row in callback_rows
    ]

    # THE HAND-OFF BRIEFS. When an agent transferred one of these calls to a person, the
    # model wrote why and a short brief of the conversation for them
    # (`handoff_attempts.reason`/`summary`, already redacted on the way in); §12 erases
    # both. Model prose about the subject's call, disclosed and masked like the summary.
    # The staff member's number is not the subject's data and is not included.
    handoffs: list[dict[str, Any]] = []
    if call_ids:
        handoff_rows = (
            await session.execute(
                text(
                    "SELECT source_call_id, started_at, outcome, reason, summary "
                    "FROM handoff_attempts WHERE source_call_id = ANY(:ids) "
                    "ORDER BY started_at ASC, id ASC"
                ),
                {"ids": call_ids},
            )
        ).all()
        handoffs = [
            {
                "call_id": str(row[0]),
                "started_at": _iso(row[1]),
                "outcome": str(row[2]),
                "reason": mask_foreign_numbers(row[3], subject_phone=phone_e164),
                "summary": mask_foreign_numbers(row[4], subject_phone=phone_e164),
            }
            for row in handoff_rows
        ]

    # THE AUTOMATED SEQUENCES THIS NUMBER IS IN. §12 stops and forgets a person's Follow-up
    # runs (`retention._erase_follow_up_runs`); a run is the business's record that this
    # number is being worked through scheduled calls and messages, and it can exist with no
    # lead at all (a run started from a date or a delivery).
    follow_up_rows = (
        await session.execute(
            text(
                "SELECT f.name, r.status, r.started_at, r.ended_at, r.end_reason "
                "FROM follow_up_runs r JOIN follow_ups f ON f.id = r.follow_up_id "
                "WHERE r.phone_e164 = :phone ORDER BY r.started_at ASC, r.id ASC"
            ),
            {"phone": phone_e164},
        )
    ).all()
    follow_ups: list[dict[str, Any]] = [
        {
            "follow_up_name": str(row[0]),
            "status": str(row[1]),
            "started_at": _iso(row[2]),
            "ended_at": _iso(row[3]),
            "end_reason": row[4],
        }
        for row in follow_up_rows
    ]

    document: dict[str, Any] = {
        "phone_e164": phone_e164,
        "generated_at": datetime.now(UTC).isoformat(),
        "erasure": await _erasure_summary(session, phone_e164=phone_e164),
        "lead": lead,
        "leads": leads,
        "calls": calls,
        "transcripts": transcripts,
        "consent": consent,
        "do_not_call": do_not_call,
        "campaign_contacts": campaign_contacts,
        "remembered": remembered,
        "callbacks": callbacks,
        "handoffs": handoffs,
        "follow_ups": follow_ups,
        "counts": {
            "leads": len(lead_rows),
            "calls": len(calls),
            "transcript_turns": turn_total,
            "consent_records": len(consent),
            "recordings_available": sum(1 for call in calls if call["recording_available"]),
            "campaign_contacts": len(campaign_contacts),
            "remembered_facts": len(remembered),
            "callbacks": len(callbacks),
            "handoffs": len(handoffs),
            "follow_ups": len(follow_ups),
        },
    }

    # Ids and counts only (hard rule 6) — AND NOT THE `subject_ref` EITHER, which this
    # line used to carry on the argument that a hash is not a number.
    #
    # `subject_ref`'s own docstring withdrew that argument: the construction is unsalted
    # and Indian mobile E.164 is a ~10^9 space anyone can enumerate in seconds, so the ref
    # is PSEUDONYMOUS — it confirms a number to a reader who already has one in mind, which
    # is exactly what a log stream forwarded to a third-party sink must not do.
    # `deletion.list_requests` states the rule ("behind `org:read` and out of every log
    # line"); this was one of the three lines contradicting it.
    #
    # NOTHING IS LOST THAT MATTERS. The disclosure's subject correlation lives in the
    # `audit_log` row `export_routes.subject_export` writes in the same transaction —
    # access-controlled, durable, and the record a regulator would actually be shown. This
    # line's job is "an export ran, and it was this big", which needs no subject at all.
    log.info(
        "subject_export_built",
        extra={"tenant_id": str(tenant_id), "calls": len(calls), "turns": turn_total},
    )
    return document


__all__ = [
    "FOREIGN_NUMBER_MARK",
    "REDACTION_PENDING",
    "build_subject_export",
    "mask_foreign_numbers",
    "subject_calls_where",
    "subject_ref",
]
