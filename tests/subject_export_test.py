"""DPDP subject access / portability export (SEC-COMP §4).

The erasure tests next door prove data goes away. These prove the other half of the
same obligation: that we can say what we hold about one person, completely, without
handing over anybody else's data in the process — and that saying it is recorded.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Sequence

from apps.api.compliance.caller_ref import active_caller_ref
from apps.api.compliance.export import (
    FOREIGN_NUMBER_MARK,
    REDACTION_PENDING,
    build_subject_export,
    mask_foreign_numbers,
    subject_ref,
)
from apps.api.compliance.export_routes import SubjectExportOut
from apps.api.compliance.export_routes import router as export_router
from apps.api.core.errors import install_error_handlers
from apps.api.db.session import tenant_session, untenanted_session
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.conftest import create_org_with_receptionist

# An Aadhaar-shaped string planted in the RAW transcript column, with its redacted twin
# in `text_redacted`. If either form of the raw string ever reaches the export, the
# redaction boundary has been crossed.
RAW_AADHAAR = "4321 8765 1234"
REDACTED_AADHAAR = "[aadhaar ••••]"


async def _tenant(role: str = "owner") -> tuple[uuid.UUID, uuid.UUID, str, str]:
    """(tenant_id, agent_id, org slug, dev bearer token) for a fresh org with a member."""
    created = await create_org_with_receptionist(
        name="Export Clinic",
        slug=f"exp-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    tenant_id, agent_id, slug = created["id"], created["agent_id"], created["slug"]

    user_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, email, created_at, updated_at) "
                "VALUES (:id, :email, now(), now())"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO memberships (id, tenant_id, user_id, role, created_at, updated_at) "
                "VALUES (:id, :tid, :uid, :role, now(), now())"
            ),
            {"id": uuid.uuid4(), "tid": tenant_id, "uid": user_id, "role": role},
        )
    return tenant_id, agent_id, str(slug), f"dev:client:{user_id}"


async def _seed_call(
    tenant_id: uuid.UUID,
    agent_id: uuid.UUID,
    *,
    phone: str,
    summary: str | None = None,
    recording: str | None = None,
    turns: Sequence[tuple[int, str, str, str | None]] = (),
) -> uuid.UUID:
    call_id = uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, status, "
                "from_e164, to_e164, started_at, ended_at, duration_s, recording_url, summary, "
                "outcome_tag, created_at, updated_at) VALUES (:id, :t, :a, :e, 'inbound', "
                "'completed', :phone, '+911140000000', now(), now(), 74, :rec, :summary, "
                "'answered', now(), now())"
            ),
            {
                "id": call_id,
                "t": tenant_id,
                "a": agent_id,
                "e": f"exec_{call_id.hex[:12]}",
                "phone": phone,
                "rec": recording,
                "summary": summary,
            },
        )
        for idx, speaker, raw, redacted in turns:
            await session.execute(
                text(
                    "INSERT INTO transcript_turns (id, tenant_id, call_id, idx, speaker, text, "
                    "text_redacted, created_at, updated_at) VALUES (:i, :t, :c, :idx, :spk, "
                    ":raw, :red, now(), now())"
                ),
                {
                    "i": uuid.uuid4(),
                    "t": tenant_id,
                    "c": call_id,
                    "idx": idx,
                    "spk": speaker,
                    "raw": raw,
                    "red": redacted,
                },
            )
    return call_id


async def _seed_lead(tenant_id: uuid.UUID, agent_id: uuid.UUID, *, phone: str) -> uuid.UUID:
    lead_id = uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO leads (id, tenant_id, agent_id, phone_e164, name, source, status, "
                "data, call_count, created_at, updated_at) VALUES (:i, :t, :a, :phone, 'Ravi', "
                "'inbound_call', 'hot', '{\"intent\": \"book\"}'::jsonb, 2, now(), now())"
            ),
            {"i": lead_id, "t": tenant_id, "a": agent_id, "phone": phone},
        )
    return lead_id


def _dumps(document: dict[str, object]) -> str:
    """`ensure_ascii=False` so the mask characters stay themselves: an escaped `\\u2022`
    would make an "is the redacted form present?" assertion silently unfalsifiable."""
    return json.dumps(document, ensure_ascii=False)


def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://api")


def _app() -> FastAPI:
    """`main.py` mounts this router; the HTTP-level tests here mount it alone so a
    failure names this surface rather than the whole app. That also keeps the
    boot-assertion contract honest: if the route ever loses its `permission_meta`,
    mounting it anywhere starts failing. (This docstring used to say the router was not
    mounted in `main.py` — it was already false, and `export_routes.py` corrected the
    same sentence in its own.)"""
    application = FastAPI()
    install_error_handlers(application)
    application.include_router(export_router)
    return application


async def test_the_export_carries_the_lead_the_calls_and_the_transcript() -> None:
    """The whole point: one number in, everything we hold about that person out."""
    phone = "+919876511001"
    tenant_id, agent_id, _slug, _token = await _tenant()
    lead_id = await _seed_lead(tenant_id, agent_id, phone=phone)
    first = await _seed_call(
        tenant_id,
        agent_id,
        phone=phone,
        summary="Caller booked an appointment.",
        recording="recordings/a.wav",
        turns=[
            (0, "agent", "Namaskaram, idi AI assistant.", "Namaskaram, idi AI assistant."),
            (1, "caller", "Naaku appointment kavali", "Naaku appointment kavali"),
        ],
    )
    second = await _seed_call(
        tenant_id, agent_id, phone=phone, turns=[(0, "caller", "Confirm cheyandi", None)]
    )
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO consent_ledger (id, tenant_id, call_id, phone_e164, purpose, "
                "status, captured_at, evidence, created_at) VALUES (:i, :t, :c, :p, 'recording', "
                "'granted', now(), '{\"span\": \"turn 1\"}'::jsonb, now())"
            ),
            {"i": uuid.uuid4(), "t": tenant_id, "c": first, "p": phone},
        )
        document = await build_subject_export(session, tenant_id=tenant_id, phone_e164=phone)

    assert document["phone_e164"] == phone, "the subject's own number is not masked from them"
    assert document["generated_at"]
    assert document["lead"] is not None
    assert document["lead"]["id"] == str(lead_id)
    assert document["lead"]["name"] == "Ravi"
    assert document["lead"]["data"] == {"intent": "book"}

    assert {call["call_id"] for call in document["calls"]} == {str(first), str(second)}
    by_id = {call["call_id"]: call for call in document["calls"]}
    assert by_id[str(first)]["summary"] == "Caller booked an appointment."
    assert by_id[str(first)]["duration_s"] == 74
    assert by_id[str(first)]["outcome_tag"] == "answered"
    # A boolean, never a link — the recording is fetched through the audited endpoint.
    assert by_id[str(first)]["recording_available"] is True
    assert by_id[str(second)]["recording_available"] is False
    assert "recording_url" not in _dumps(document)

    turns = {entry["call_id"]: entry["turns"] for entry in document["transcripts"]}
    assert [turn["idx"] for turn in turns[str(first)]] == [0, 1]
    assert turns[str(first)][1]["speaker"] == "caller"
    assert turns[str(first)][1]["text"] == "Naaku appointment kavali"
    # A turn the redaction pass has not reached yet is named as such, never released raw.
    assert turns[str(second)][0]["text"] == REDACTION_PENDING

    assert len(document["consent"]) == 1
    assert document["consent"][0]["status"] == "granted"
    assert document["consent"][0]["call_id"] == str(first)
    # The consent EVIDENCE is a raw transcript span; the subject is told it exists.
    assert document["consent"][0]["evidence_recorded"] is True
    assert "span" not in _dumps(document)

    assert document["counts"] == {
        "leads": 1,
        "calls": 2,
        "transcript_turns": 3,
        "consent_records": 1,
        "recordings_available": 1,
        # D-510: the uploaded list and what an agent remembers. Zero here because this
        # fixture builds neither — the point of the equality is that a new section of a
        # DISCLOSURE cannot appear without a test saying so.
        "campaign_contacts": 0,
        "remembered_facts": 0,
        "callbacks": 0,
        "handoffs": 0,
        "follow_ups": 0,
    }


async def test_transcripts_are_the_redacted_view_never_the_raw_text() -> None:
    """A subject access request entitles the subject to THEIR data. A transcript can
    carry a third party's, so the export reads `text_redacted` — hard rule 5's
    redacted-by-default is reinforced here, not relaxed, because this is the response
    that leaves the client's screen and travels to an outsider."""
    phone = "+919876511002"
    tenant_id, agent_id, _slug, _token = await _tenant()
    await _seed_call(
        tenant_id,
        agent_id,
        phone=phone,
        summary=f"Caller read out {RAW_AADHAAR} and asked us to call +919000012345 instead.",
        turns=[
            (0, "caller", f"naa aadhaar {RAW_AADHAAR}", f"naa aadhaar {REDACTED_AADHAAR}"),
            (1, "agent", "Thank you.", "Thank you."),
        ],
    )
    async with tenant_session(tenant_id) as session:
        document = await build_subject_export(session, tenant_id=tenant_id, phone_e164=phone)

    serialized = _dumps(document)
    assert RAW_AADHAAR not in serialized, "the raw transcript column must never ship"
    assert RAW_AADHAAR.replace(" ", "") not in serialized
    assert REDACTED_AADHAAR in serialized, "the redacted view IS what the subject gets"

    # The summary is model-written prose with no schema constraining it, so any OTHER
    # phone-shaped run is masked on the way out. The subject's own number is not.
    assert "+919000012345" not in serialized
    assert "9000012345" not in serialized
    assert document["phone_e164"] == phone


async def test_a_number_we_hold_nothing_about_gets_an_empty_but_valid_document() -> None:
    """ "We hold no data about you" is a complete and legally meaningful answer. A 404
    would say the request failed, which is a different and untrue statement."""
    tenant_id, _agent_id, _slug, _token = await _tenant()
    unknown = "+919876511003"
    async with tenant_session(tenant_id) as session:
        document = await build_subject_export(session, tenant_id=tenant_id, phone_e164=unknown)

    assert document["phone_e164"] == unknown
    assert document["generated_at"]
    assert document["lead"] is None
    assert document["calls"] == []
    assert document["transcripts"] == []
    assert document["consent"] == []
    assert document["counts"] == {
        "leads": 0,
        "calls": 0,
        "transcript_turns": 0,
        "consent_records": 0,
        "recordings_available": 0,
        "campaign_contacts": 0,
        "remembered_facts": 0,
        "callbacks": 0,
        "handoffs": 0,
        "follow_ups": 0,
    }


async def test_one_tenants_export_never_reaches_another_tenants_calls() -> None:
    """The same person may have called two of our clients. Each client's export is
    theirs alone — RLS does the isolating, and this proves the export does not undo it
    (hard rule 1)."""
    phone = "+919876511004"
    tenant_a, agent_a, _slug_a, _token_a = await _tenant()
    tenant_b, agent_b, _slug_b, _token_b = await _tenant()
    call_a = await _seed_call(tenant_a, agent_a, phone=phone, summary="A's conversation.")
    await _seed_lead(tenant_a, agent_a, phone=phone)
    call_b = await _seed_call(tenant_b, agent_b, phone=phone, summary="B's conversation.")

    async with tenant_session(tenant_b) as session:
        document = await build_subject_export(session, tenant_id=tenant_b, phone_e164=phone)

    ids = {call["call_id"] for call in document["calls"]}
    assert ids == {str(call_b)}
    assert str(call_a) not in _dumps(document)
    assert "A's conversation." not in _dumps(document)
    # A's lead row is A's alone, even though the phone number matches.
    assert document["lead"] is None
    assert document["counts"]["calls"] == 1


async def test_the_response_model_declares_the_whole_document() -> None:
    """The model and the builder are pinned to each other, in both directions.

    `SubjectExportOut` is `extra="forbid"`, so a field added to `build_subject_export`
    and not declared fails HERE rather than being silently dropped from a disclosure
    that is supposed to be complete — and a field declared but no longer built fails as
    a missing key. That two-way pinning is the whole reason the document is modelled
    instead of returned as `dict[str, Any]`: the redaction guardrail inspects response
    MODELS, and a free dict is a field it cannot see at all.
    """
    phone = "+919876511009"
    tenant_id, agent_id, _slug, _token = await _tenant()
    await _seed_lead(tenant_id, agent_id, phone=phone)
    await _seed_call(
        tenant_id,
        agent_id,
        phone=phone,
        turns=[(0, "caller", RAW_AADHAAR, REDACTED_AADHAAR), (1, "agent", "Sare", None)],
    )
    async with tenant_session(tenant_id) as session:
        document = await build_subject_export(session, tenant_id=tenant_id, phone_e164=phone)
        empty = await build_subject_export(session, tenant_id=tenant_id, phone_e164="+919876511010")

    model = SubjectExportOut.model_validate(document)
    assert model.model_dump(mode="json") == document, "the model must not reshape the document"
    # The empty document is a DIFFERENT shape at every optional point (`lead is None`,
    # empty lists), and it is the one a client is most likely to file as an answer.
    assert SubjectExportOut.model_validate(empty).lead is None

    # The two fields the guardrail is exempted on, asserted rather than assumed: the
    # exemption entries in `check_redaction_exposure` name this test.
    assert model.transcripts[0].turns[0].text == REDACTED_AADHAAR
    assert model.transcripts[0].turns[1].text == REDACTION_PENDING
    assert RAW_AADHAAR not in json.dumps(document)


async def test_an_undeclared_field_in_the_document_is_refused_not_dropped() -> None:
    """The mutation that proves the pinning above is load-bearing.

    An `extra="ignore"` model would drop this key and answer 200 with an incomplete
    disclosure. Fail loudly instead: on this endpoint a quietly missing field is a
    subject access response that omits part of the person's record.
    """
    import pydantic

    try:
        SubjectExportOut.model_validate(
            {
                "phone_e164": "+919876511011",
                "generated_at": "2026-08-14T06:00:00+00:00",
                "lead": None,
                "calls": [],
                "transcripts": [],
                "consent": [],
                "counts": {
                    "leads": 0,
                    "calls": 0,
                    "transcript_turns": 0,
                    "consent_records": 0,
                    "recordings_available": 0,
                    "campaign_contacts": 0,
                    "remembered_facts": 0,
                    "callbacks": 0,
                    "handoffs": 0,
                },
                "whatsapp_threads": [{"text": "raw message body"}],
            }
        )
    except pydantic.ValidationError as error:
        assert "whatsapp_threads" in str(error)
    else:  # pragma: no cover - the assertion is the failure
        raise AssertionError("an undeclared field must not pass silently")


async def test_the_export_is_audited_and_the_audit_names_no_phone_number(caplog) -> None:  # type: ignore[no-untyped-def]
    """An export of one person's personal data is exactly the event `audit_log` exists
    to make answerable later. The subject is identified by a hash: the audit trail must
    not become a searchable index of everyone who exercised a right (hard rule 6)."""
    # `audit_log` is the one table here that is NOT tenant-scoped and NOT truncated
    # between runs, so a fixed number would match yesterday's row by its own hash.
    phone = f"+9198765{uuid.uuid4().int % 100000:05d}"
    tenant_id, agent_id, slug, token = await _tenant(role="owner")
    await _seed_lead(tenant_id, agent_id, phone=phone)
    await _seed_call(tenant_id, agent_id, phone=phone, turns=[(0, "caller", "Hello", "Hello")])

    with caplog.at_level(logging.INFO):
        async with _client(_app()) as http:
            response = await http.post(
                "/v1/compliance/subject-export",
                json={"phone": phone},
                headers={"Authorization": f"Bearer {token}", "X-Org-Slug": slug},
            )
    assert response.status_code == 200
    assert response.json()["counts"]["calls"] == 1

    async with untenanted_session() as session:
        row = (
            await session.execute(
                text(
                    "SELECT object_id, object_type, actor_type, tenant_id FROM audit_log "
                    "WHERE action = 'dpdp.subject_export' AND tenant_id = :tid"
                ),
                {"tid": tenant_id},
            )
        ).first()
    assert row is not None, "an unaudited export of personal data is a rule-5 violation"
    assert row[0] == subject_ref(phone)
    assert row[1] == "data_subject"
    assert row[2] == "user"
    assert str(row[3]) == str(tenant_id)

    digits = phone.lstrip("+")
    national = digits[-10:]
    assert national not in str(row[0]), "the audit row identifies the subject by hash"

    # The summary rides the log stream (audit_log has no summary column), so that is
    # where it has to be checked.
    summaries = [record for record in caplog.records if record.getMessage() == "audit"]
    assert summaries, "write_audit emits the summary it was given"
    emitted = json.dumps(
        {key: str(value) for key, value in summaries[-1].__dict__.items()}, default=str
    )
    assert national not in emitted
    assert digits not in emitted
    # Nor the ref: an unsalted digest of a number in a ~10^9 space confirms the number to
    # anyone reading the log with a candidate in mind. The chained row carries it.
    assert subject_ref(phone) not in emitted


async def test_the_subjects_own_number_survives_the_export_in_every_form_it_is_written() -> None:
    """The mask must not swallow the SUBJECT's own number, however the model wrote it.

    This document is addressed to the person whose number it is, and a DPDP subject
    access response that redacts the requester's own identifier from their own record
    is not a completeness answer — it reads as "we hold something here we will not show
    you", which is the accusation the export exists to answer. The three spellings
    (`+91…`, `91…`, bare national) are one person, and a mask that matched only the
    stored spelling would blank the other two.
    """
    subject = "+919876511002"
    for spelling in ("+919876511002", "919876511002", "9876511002", "౯౮౭౬౫౧౧౦౦౨"):
        masked = mask_foreign_numbers(
            f"Caller confirmed {spelling} is the right number.", subject_phone=subject
        )
        assert masked is not None
        assert spelling in masked, f"the subject's own number written as {spelling} was masked"
        assert FOREIGN_NUMBER_MARK not in masked


async def test_a_digit_run_too_short_to_be_a_number_is_left_as_the_subject_wrote_it() -> None:
    """Digit runs shorter than a phone number are prose, and prose is the subject's data.

    The regex that finds phone-shaped runs is deliberately loose — it has to be, to catch
    a number a model wrote with spaces in it — so the digit-count test is what keeps a
    budget, a flat number or a quoted amount from coming back as `[number]`. Over-masking
    here is not a safe failure: it silently corrupts the record the subject is entitled
    to read, and they have no way to know a mask stood where a figure used to.
    """
    masked = mask_foreign_numbers(
        "Quoted a budget of 20 00 000 for the flat.", subject_phone="+919876511002"
    )

    assert masked == "Quoted a budget of 20 00 000 for the flat.", masked
    assert FOREIGN_NUMBER_MARK not in masked


async def test_a_person_on_an_uploaded_list_who_never_called_is_not_told_we_hold_nothing() -> None:
    """§11 REPORTED NOTHING ABOUT A RECORD §12 ERASES, and this is who it failed.

    `campaign_contacts` is scrubbed by a subject erasure and appeared nowhere in the
    disclosure. So a person whose number a client uploaded, and who never rang us, asked
    what we hold and was told: nothing. That sentence was false, and false for the one
    group least able to know better — they have had no contact with this product through
    which to learn that it holds their number, which is exactly why they are the ones who
    write in and ask.

    The `custom` column is deliberately NOT disclosed field-by-field: it holds whatever
    columns the client uploaded as merge variables, in shapes we do not model and cannot
    promise to render safely (hard rule 6 — a disclosure is not a dump). The subject is
    told such data EXISTS so they can ask for it specifically, which is the same halfway
    house the recording boolean and the consent-evidence boolean already take.

    FAILS IF: the export stops reading `campaign_contacts`, or starts returning `custom`.
    """
    tenant_id, agent_id, _, _ = await _tenant()
    stranger = f"+91906{uuid.uuid4().int % 10000000:07d}"
    campaign_id = uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO campaigns (id, tenant_id, agent_id, name, classification, "
                "status, concurrency, created_at, updated_at) VALUES (:i, :t, :a, "
                "'Diwali offers', 'service', 'draft', 3, now(), now())"
            ),
            {"i": campaign_id, "t": tenant_id, "a": agent_id},
        )
        await session.execute(
            text(
                "INSERT INTO campaign_contacts (id, tenant_id, campaign_id, phone_e164, "
                "name, custom, status, attempts, created_at, updated_at) VALUES "
                "(:i, :t, :c, :p, 'Anitha', '{\"city\": \"Guntur\"}'::jsonb, 'pending', 0, "
                "now(), now())"
            ),
            {"i": uuid.uuid4(), "t": tenant_id, "c": campaign_id, "p": stranger},
        )
        await session.commit()

    async with tenant_session(tenant_id) as session:
        document = await build_subject_export(session, tenant_id=tenant_id, phone_e164=stranger)

    assert document["counts"]["calls"] == 0, "the fixture must be someone who never called"
    listed = document["campaign_contacts"]
    assert len(listed) == 1, "a number on an uploaded list was reported as nothing held"
    entry = listed[0]
    assert entry["campaign_name"] == "Diwali offers"
    assert entry["status"] == "pending"
    assert entry["has_custom_fields"] is True
    assert document["counts"]["campaign_contacts"] == 1

    # The client's own uploaded columns must not be in the document, by value or by key.
    rendered = json.dumps(document)
    assert "Guntur" not in rendered, "a client's uploaded merge variable reached the export"
    assert "custom" not in {k for e in listed for k in e}


async def test_what_an_agent_remembers_is_disclosed_and_a_scrubbed_memory_is_not() -> None:
    """OUR sentence about a person, which a subject access request exists to surface.

    Unlike a campaign's `custom` fields — the client's data about the person — a caller
    memory is a sentence WE wrote about them, so it is disclosed in full rather than as a
    boolean. A scrubbed row is excluded: an erased memory is gone, and listing it as an
    empty string would imply we still hold something.

    Drives the store directly rather than through the distiller, whose model call is not
    what this test is about.
    """
    tenant_id, agent_id, _, _ = await _tenant()
    caller = f"+91905{uuid.uuid4().int % 10000000:07d}"
    ref = active_caller_ref(tenant_id, caller)
    async with tenant_session(tenant_id) as session:
        # THE SCRUBBED ROW CARRIES AN EMPTY FACT, and it is not a choice of this fixture:
        # `ck_caller_memories_scrubbed_is_empty` refuses a scrubbed row that still holds
        # text, so "forgotten but still readable" is unconstructible in this database. The
        # exclusion below is therefore belt-and-braces over a constraint, which is the
        # right order — but a reader should know the database is the one holding the line.
        for fact, scrubbed in (("asked about weekend appointments", None), ("", "now()")):
            await session.execute(
                text(
                    "INSERT INTO caller_memories (id, tenant_id, agent_id, subject_ref, "
                    "subject_ref_kek_id, fact, occurred_at, scrubbed_at, created_at, "
                    f"updated_at) VALUES (:i, :t, :a, :r, :k, :f, now(), {scrubbed or 'NULL'}, "
                    "now(), now())"
                ),
                {
                    "i": uuid.uuid4(),
                    "t": tenant_id,
                    "a": agent_id,
                    "r": ref.ref,
                    "k": ref.kek_id,
                    "f": fact,
                },
            )
        await session.commit()

    async with tenant_session(tenant_id) as session:
        document = await build_subject_export(session, tenant_id=tenant_id, phone_e164=caller)

    facts = [entry["fact"] for entry in document["remembered"]]
    assert facts == ["asked about weekend appointments"]
    assert document["counts"]["remembered_facts"] == 1
    assert document["counts"]["remembered_facts"] == 1, "a scrubbed memory was disclosed"
    assert all(entry["fact"] for entry in document["remembered"]), (
        "an emptied memory was listed, which tells the subject we hold something we do not"
    )


async def test_a_promised_call_back_is_disclosed_with_its_note_masked() -> None:
    """§12 erases `scheduled_callbacks` — the number and the agent's note of what the
    caller wanted — so §11 has to report it. A caller who asked to be rung back and then
    asked what we hold was told nothing about the promise.

    FAILS IF: the export stops reading `scheduled_callbacks`, or releases another person's
    number from the note unmasked.
    """
    tenant_id, agent_id, _, _ = await _tenant()
    caller = f"+91904{uuid.uuid4().int % 10000000:07d}"
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO scheduled_callbacks (id, tenant_id, agent_id, "
                "source_execution_id, phone_e164, requested_at, booked_at, status, note, "
                "created_at, updated_at) VALUES (:i, :t, :a, :e, :p, now() + interval '1 day', "
                "now(), 'scheduled', :n, now(), now())"
            ),
            {
                "i": uuid.uuid4(),
                "t": tenant_id,
                "a": agent_id,
                "e": f"exec-{uuid.uuid4().hex[:8]}",
                "p": caller,
                "n": "Wants a call about the plot; or ring his brother on 9876500123",
            },
        )
        await session.commit()

    async with tenant_session(tenant_id) as session:
        document = await build_subject_export(session, tenant_id=tenant_id, phone_e164=caller)

    [promise] = document["callbacks"]
    assert promise["status"] == "scheduled"
    assert promise["requested_at"] and promise["booked_at"]
    assert promise["settled_at"] is None
    assert promise["note"].startswith("Wants a call about the plot")
    assert "9876500123" not in promise["note"], "another person's number left unmasked"
    assert document["counts"]["callbacks"] == 1
    SubjectExportOut.model_validate(document)


async def test_a_hand_off_brief_about_the_call_is_disclosed_without_the_staff_number() -> None:
    """The model's brief for the person a call was transferred to is prose about the
    subject's call, and §12 erases it — so §11 reports it. The staff member's number is
    theirs, not the subject's, and stays out.

    FAILS IF: the export stops reading `handoff_attempts`, or carries the destination.
    """
    caller = f"+91903{uuid.uuid4().int % 10000000:07d}"
    staff = "+919000011111"
    tenant_id, agent_id, _, _ = await _tenant()
    call_id = await _seed_call(tenant_id, agent_id, phone=caller)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO handoff_attempts (id, tenant_id, agent_id, source_execution_id, "
                "source_call_id, destination_e164, started_at, reason, summary, outcome, "
                "settled_at, created_at, updated_at) VALUES (:i, :t, :a, :ex, :cid, :dest, "
                "now(), 'wants a price', 'Asked about the 2BHK; brother on 9876500124', "
                "'connected', now(), now(), now())"
            ),
            {
                "i": uuid.uuid4(),
                "t": tenant_id,
                "a": agent_id,
                "ex": f"exec-{uuid.uuid4().hex[:8]}",
                "cid": call_id,
                "dest": staff,
            },
        )
        await session.commit()

    async with tenant_session(tenant_id) as session:
        document = await build_subject_export(session, tenant_id=tenant_id, phone_e164=caller)

    [handoff] = document["handoffs"]
    assert handoff["call_id"] == str(call_id)
    assert handoff["outcome"] == "connected"
    assert handoff["reason"] == "wants a price"
    assert handoff["summary"].startswith("Asked about the 2BHK")
    assert "9876500124" not in handoff["summary"], "another person's number left unmasked"
    assert staff not in json.dumps(document) and staff[3:] not in json.dumps(document)
    assert document["counts"]["handoffs"] == 1
    SubjectExportOut.model_validate(document)


async def test_a_forwarded_call_showing_the_business_number_is_found_by_its_lead() -> None:
    """A forwarded call that showed the business's own number (`caller_id_hidden`, D-746)
    carries that number in `from_e164` and reaches the caller only through the lead filed
    under the number they gave. The erasure finds it that way, so the access answer must.

    FAILS IF: the export locates calls by the number columns alone.
    """
    caller = f"+91904{uuid.uuid4().int % 10000000:07d}"
    business = f"+91402{uuid.uuid4().int % 10000000:07d}"
    tenant_id, agent_id, _, _ = await _tenant()
    lead_id = await _seed_lead(tenant_id, agent_id, phone=caller)
    call_id = await _seed_call(
        tenant_id,
        agent_id,
        phone=business,
        turns=[(0, "caller", "naaku delivery kavali", "naaku delivery kavali")],
    )
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE calls SET lead_id = :l, caller_id_hidden = true WHERE id = :c"),
            {"l": lead_id, "c": call_id},
        )

    async with tenant_session(tenant_id) as session:
        document = await build_subject_export(session, tenant_id=tenant_id, phone_e164=caller)

    assert [c["call_id"] for c in document["calls"]] == [str(call_id)]
    assert [t["call_id"] for t in document["transcripts"]] == [str(call_id)]
    assert document["counts"]["calls"] == 1
    SubjectExportOut.model_validate(document)


async def test_the_business_number_a_forward_showed_does_not_reach_that_callers_call() -> None:
    """The number a forward showed is the business's own (D-746) — often the owner's own
    mobile. An access request for it must not hand over the forwarded caller's call and
    transcript: that conversation is the caller's, found through their lead.

    FAILS IF: the export matches a hidden call by `from_e164`.
    """
    caller = f"+91904{uuid.uuid4().int % 10000000:07d}"
    business = f"+91402{uuid.uuid4().int % 10000000:07d}"
    tenant_id, agent_id, _, _ = await _tenant()
    lead_id = await _seed_lead(tenant_id, agent_id, phone=caller)
    hidden = await _seed_call(
        tenant_id,
        agent_id,
        phone=business,
        turns=[(0, "caller", "naaku delivery kavali", "naaku delivery kavali")],
    )
    own = await _seed_call(tenant_id, agent_id, phone=business)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE calls SET lead_id = :l, caller_id_hidden = true WHERE id = :c"),
            {"l": lead_id, "c": hidden},
        )

    async with tenant_session(tenant_id) as session:
        document = await build_subject_export(session, tenant_id=tenant_id, phone_e164=business)

    assert [c["call_id"] for c in document["calls"]] == [str(own)]
    assert document["transcripts"] == []


def test_a_calls_next_step_note_is_masked_like_its_objections() -> None:
    """The next step's note is the caller's words too; another person's number in it is
    masked and the subject's own is left as written."""
    from apps.api.compliance.export import _insights

    subject = "+919876511002"
    document = _insights(
        {
            "outcome": "callback",
            "objections": [{"kind": "price", "text": "Ask 9876511003 first"}],
            "next_step": {"kind": "callback", "note": "Ring 9876511003, not 9876511002"},
        },
        subject_phone=subject,
    )
    assert document is not None
    note = document["next_step"]["note"]
    assert "9876511003" not in note and FOREIGN_NUMBER_MARK in note
    assert "9876511002" in note
    assert FOREIGN_NUMBER_MARK in document["objections"][0]["text"]
