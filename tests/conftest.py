"""Shared pytest config.

Windows dev machines: psycopg async cannot run on the default ProactorEventLoop —
pytest-asyncio picks up this policy fixture and uses the selector loop instead.
Linux (CI, VPS) is unaffected.
"""

import asyncio
import io
import json
import os
import shutil
import sys
import tempfile
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from apps.api.compliance.caller_memory import CALLER_MEMORY_ATTESTATION_VERSION
from apps.api.core.settings import get_settings
from apps.api.db.session import untenanted_session
from apps.workers import storage
from botocore.exceptions import ClientError
from sqlalchemy import text


async def create_org_with_receptionist(*, language: str = "te-IN", **kwargs: Any) -> dict[str, Any]:
    """`admin.service.create_organization`, plus the draft inbound receptionist and its
    extraction schema that every new account was born with before D-853.

    A new account starts with no agent now; most suites need one to have anything to dial,
    publish or bill, so they build it here (`add_receptionist_for_tests`). The result
    carries `agent_id` and `extraction_schema_id` as the old return value did."""
    from apps.api.admin import service as admin_service

    created = await admin_service.create_organization(**kwargs)
    agent_id, schema_id = await add_receptionist_for_tests(
        created["id"],
        name=kwargs["name"],
        vertical_template=kwargs["vertical_template"],
        language=language,
    )
    return {**created, "agent_id": agent_id, "extraction_schema_id": schema_id}


async def add_receptionist_for_tests(
    tenant_id: uuid.UUID, *, name: str, vertical_template: str, language: str = "te-IN"
) -> tuple[uuid.UUID, uuid.UUID]:
    """A draft inbound receptionist for an existing account, made the way the birth
    transaction made it before D-853: `create_agent` for the row and the business type's
    fields as extraction schema version 1. Returns (agent_id, extraction_schema_id)."""
    from apps.api.agents.lifecycle import create_agent
    from apps.api.db.base import uuid7
    from apps.api.db.session import tenant_session
    from calevate_shared import verticals

    schema_id = uuid7()
    fields = verticals.of(vertical_template).field_dicts()
    async with tenant_session(tenant_id) as session:
        agent_id = await create_agent(
            session,
            tenant_id=tenant_id,
            name=f"{name} receptionist",
            direction="inbound",
            language_primary=language,
        )
        await session.execute(
            text(
                "INSERT INTO extraction_schemas (id, tenant_id, agent_id, version, fields, "
                "created_at, updated_at) VALUES (:id, :tid, :aid, 1, CAST(:fields AS jsonb), "
                "now(), now())"
            ),
            {"id": schema_id, "tid": tenant_id, "aid": agent_id, "fields": json.dumps(fields)},
        )
        await session.execute(
            text("UPDATE agents SET extraction_schema_id = :sid WHERE id = :aid"),
            {"sid": schema_id, "aid": agent_id},
        )
    return agent_id, schema_id


async def bind_number_for_tests(
    session: Any,
    tenant_id: uuid.UUID | str,
    agent_id: uuid.UUID | str | None,
    *,
    series: str = "140",
    dlt_status: str = "registered",
    e164: str | None = None,
) -> uuid.UUID:
    """Bind a number to an agent on the caller's session; returns the `phone_numbers.id`.

    The one place a fixture gives an agent a number to dial from.
    """
    from apps.api.db.base import uuid7
    from calevate_shared.carrier import ENGINE_NUMBER_PROVIDER

    # An engine dials only its own numbers, so the dial gate presents a number recorded under
    # that engine and nothing else, and a lawful fixture records it there. The fake keeps the
    # NULL provider.
    held_by = ENGINE_NUMBER_PROVIDER.get(get_settings().engine)
    number_id = uuid7()
    await session.execute(
        text(
            "INSERT INTO phone_numbers (id, tenant_id, agent_id, e164, series, dlt_status, "
            "provider, direction, created_at, updated_at) VALUES (:id, :tid, :aid, :e, "
            ":series, :dlt, :prov, :dir, now(), now())"
        ),
        {
            "id": number_id,
            "tid": tenant_id,
            "aid": agent_id,
            "e": e164 or f"+9180{uuid.uuid4().int % 10**8:08d}",
            "series": series,
            "dlt": dlt_status,
            "prov": held_by,
            "dir": "both" if held_by else "inbound",
        },
    )
    return number_id


async def arm_agent_for_outbound(
    tenant_id: uuid.UUID,
    agent_id: uuid.UUID,
    *,
    series: str = "140",
) -> None:
    """Give a tenant+agent what every OUTBOUND dial requires: a verified KYC record and a
    current pledge (D-692), plus the DLT records and one bound number older fixtures expect.

    ONE number, so `resolve_caller_id` presents it (with several and no campaign choice it
    sends none, D-793). Idempotent: re-arming an already-armed agent adds nothing. It does
    NOT soften the gate — production records the same facts through the audited surfaces.
    """
    from apps.api.campaigns import service as campaigns
    from apps.api.db.session import tenant_session

    async with tenant_session(tenant_id) as session:
        await campaigns.record_dlt_registration(
            session,
            tenant_id=tenant_id,
            pe_id=f"1102{uuid.uuid4().int % 10**9:09d}",
            entity_name="Armed Test Co",
            status="active",
            tm_link_status="active",
            registered_at=datetime.now(UTC) - timedelta(days=30),
        )
        existing = (
            await session.execute(
                text(
                    "SELECT 1 FROM phone_numbers WHERE agent_id = :aid "
                    "AND dlt_status = 'registered' LIMIT 1"
                ),
                {"aid": agent_id},
            )
        ).first()
        if existing is None:
            await bind_number_for_tests(session, tenant_id, agent_id, series=series)
    # D-692: every outbound dial needs a verified KYC record and a current no-cold-calls
    # pledge, on every tier.
    await verify_kyc_and_pledge_for_tests(tenant_id)


async def declare_calling_numbers_for_tests(tenant_id: uuid.UUID, agent_id: uuid.UUID) -> None:
    """Record the account's current calling-number declaration covering the agent's numbers,
    signed by its owner: from `a2p_declaration_enforced_from` an undeclared number cannot
    place an automated call (D-941)."""
    from apps.api.compliance.autodialer import (
        DECLARATION_TEXT_SHA256,
        DECLARATION_VERSION,
        agent_calling_numbers,
        record_declaration,
    )
    from apps.api.db.session import tenant_session

    async with tenant_session(tenant_id) as session:
        owner = (
            await session.execute(
                text("SELECT user_id FROM memberships WHERE role = 'owner' LIMIT 1")
            )
        ).scalar_one()
        await record_declaration(
            session,
            tenant_id=tenant_id,
            notified_on=date(2026, 10, 1),
            recorded_by=owner,
            attestation_version=DECLARATION_VERSION,
            attestation_sha256=DECLARATION_TEXT_SHA256,
            declared_clis=await agent_calling_numbers(session, agent_id=agent_id),
        )


PDF_BYTES = b"%PDF-1.7\n% calevate test certificate\n%%EOF\n"


async def put_business_on_file_for_tests(
    tenant_id: uuid.UUID, *, entity_type: str = "sole_proprietorship"
) -> uuid.UUID:
    """The business details and certificate D-692 requires before either KYC path.

    Through the production writers, sealed the production way; the object itself is not
    stored, because these tests are about the record and the gate, not the bucket. Returns
    the `kyc_documents.id` of the certificate.
    """
    from apps.api.compliance.kyc import read_kyc, save_business_details
    from apps.api.compliance.kyc_documents import (
        accept_upload,
        current_documents,
        new_document_id,
        record_document,
        seal_document,
    )
    from apps.api.db.session import tenant_session

    async with tenant_session(tenant_id) as session:
        on_file = (await current_documents(session, tenant_id=tenant_id)).get("business")
        named = (await read_kyc(session, tenant_id=tenant_id)).legal_business_name
    if on_file is not None and named:
        return on_file.id
    owner = await _owner_of(tenant_id)
    document_id = new_document_id()
    accepted = accept_upload(filename="certificate.pdf", data=PDF_BYTES)
    async with tenant_session(tenant_id) as session:
        await save_business_details(
            session,
            tenant_id=tenant_id,
            entity_type=entity_type,
            legal_business_name="Fixture Traders",
            gst_registered=False,
            gstin=None,
            owner_name="Ravi Kumar",
        )
        await record_document(
            session,
            tenant_id=tenant_id,
            document_id=document_id,
            slot="business",
            kind="udyam",
            object_key=f"kyc-documents/{tenant_id}/{document_id}.pdf",
            accepted=accepted,
            sealed=seal_document(tenant_id=tenant_id, document_id=document_id, data=PDF_BYTES),
            uploaded_by_user_id=owner,
        )
    return document_id


async def verify_kyc_and_pledge_for_tests(tenant_id: uuid.UUID) -> None:
    """Give a tenant the two facts D-692 made the outbound precondition.

    Through the production writers (`record_kyc` with the operator the CHECK demands, and
    `accept_pledge` with the current text's hash), so it softens no gate:
    `tests/kyc_two_paths_test.py` proves both refusals by leaving them out. Idempotent.
    """
    from apps.api.compliance.kyc import read_kyc, record_kyc
    from apps.api.compliance.outbound_pledge import (
        PLEDGE_TEXT_SHA256,
        PLEDGE_VERSION,
        accept_pledge,
        read_pledge,
    )
    from apps.api.db.base import uuid7
    from apps.api.db.session import tenant_session, untenanted_session

    async with tenant_session(tenant_id) as session:
        verified = (await read_kyc(session, tenant_id=tenant_id)).is_verified
        pledged = (await read_pledge(session, tenant_id=tenant_id)).is_current
    if not verified:
        admin_id = uuid7()
        async with untenanted_session() as session:
            await session.execute(
                text(
                    "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                    "VALUES (:id, 'KYC Reviewer', 'operator', now(), now())"
                ),
                {"id": admin_id},
            )
        async with tenant_session(tenant_id) as session:
            await record_kyc(
                session,
                tenant_id=tenant_id,
                status="verified",
                entity_type="private_limited",
                document_kind="cin",
                document_ref=f"U74999TG2020PTC{uuid.uuid4().int % 10**6:06d}",
                verified_by_admin_id=admin_id,
            )
    if not pledged:
        user_id = await _owner_of(tenant_id)
        async with tenant_session(tenant_id) as session:
            await accept_pledge(
                session,
                tenant_id=tenant_id,
                user_id=user_id,
                version=PLEDGE_VERSION,
                text_sha256=PLEDGE_TEXT_SHA256,
                ip=None,
            )


async def turn_pip_on_for_tests(tenant_id: uuid.UUID) -> None:
    """The account owner turning Pip on (D-788), through the production writer with the
    current disclosure's version and hash, so it softens no gate:
    `tests/pip_consent_test.py` proves the refusal by leaving it out. Idempotent."""
    from apps.api.copilot.consent import (
        DISCLOSURE_TEXT_SHA256,
        DISCLOSURE_VERSION,
        read_consent,
        record_consent,
    )
    from apps.api.db.session import tenant_session

    async with tenant_session(tenant_id) as session:
        if (await read_consent(session, tenant_id=tenant_id)).unmasked:
            return
    user_id = await _owner_of(tenant_id)
    async with tenant_session(tenant_id) as session:
        await record_consent(
            session,
            tenant_id=tenant_id,
            user_id=user_id,
            version=DISCLOSURE_VERSION,
            text_sha256=DISCLOSURE_TEXT_SHA256,
            ip=None,
        )


async def make_tenant_with_pip(role: str = "owner") -> tuple[uuid.UUID, str, str]:
    """`tests.api_security_test._make_tenant`, with Pip turned on for the account."""
    from tests.api_security_test import _make_tenant

    made = await _make_tenant(role)
    await turn_pip_on_for_tests(made[0])
    return made


#: A business profile complete enough for an agent to go live (D-695): open round the
#: clock, one address, one service, one person to hand a caller to. Round-the-clock hours
#: keep the after-hours flag and the handover rota out of the way of a test about
#: something else; a test whose subject is hours sets its own.
COMPLETE_PROFILE: dict[str, Any] = {
    "hours": [
        {"day": day, "opens": "00:00", "closes": "23:59"}
        for day in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
    ],
    "branches": [{"label": "Main", "address": "1 Test Road, Hyderabad 500001"}],
    "services": [{"name": "Consultation", "price_inr": "500"}],
    "contacts": [{"label": "Front desk", "phone_e164": "+919000000999"}],
}


async def seed_business_profile(
    tenant_id: uuid.UUID, profile: dict[str, Any] | None = None, *, replace: bool = True
) -> None:
    """Store a business profile WITHOUT carrying it to the agents: no prompt version is
    minted and nothing is published, so a fixture changes no agent's script. A test about
    the fan-out itself calls `profile_service.save_profile` instead."""
    import json

    from apps.api.db.base import uuid7
    from apps.api.db.session import tenant_session
    from apps.api.tenancy.profile_service import ProfilePatch, hours_map

    patch = ProfilePatch.model_validate(profile or COMPLETE_PROFILE)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO business_profiles (id, tenant_id, hours, branches, services) "
                "VALUES (:id, :tid, CAST(:hours AS jsonb), CAST(:branches AS jsonb), "
                "CAST(:services AS jsonb)) ON CONFLICT (tenant_id) DO "
                + (
                    "UPDATE SET hours = EXCLUDED.hours, branches = EXCLUDED.branches, "
                    "services = EXCLUDED.services"
                    if replace
                    else "NOTHING"
                )
            ),
            {
                "id": uuid7(),
                "tid": tenant_id,
                "hours": json.dumps(hours_map(patch.hours or [])),
                "branches": json.dumps([b.model_dump() for b in patch.branches or []]),
                "services": json.dumps([s.model_dump() for s in patch.services or []]),
            },
        )
        for position, contact in enumerate(patch.contacts or []):
            await session.execute(
                text(
                    "INSERT INTO business_contacts (id, tenant_id, position, label, phone_e164) "
                    "SELECT :id, :tid, :pos, :label, :phone WHERE NOT EXISTS "
                    "(SELECT 1 FROM business_contacts WHERE phone_e164 = :phone)"
                ),
                {
                    "id": uuid7(),
                    "tid": tenant_id,
                    "pos": position,
                    "label": contact.label,
                    "phone": contact.phone_e164,
                },
            )


async def business_contact(
    tenant_id: uuid.UUID, *, phone: str = "+919000000555", label: str = "Reception"
) -> uuid.UUID:
    """One business contact, for a test that puts somebody on an agent's handover list."""
    from apps.api.db.base import uuid7
    from apps.api.db.session import tenant_session

    async with tenant_session(tenant_id) as session:
        existing = (
            await session.execute(
                text("SELECT id FROM business_contacts WHERE phone_e164 = :p"), {"p": phone}
            )
        ).scalar()
        if existing is not None:
            return uuid.UUID(str(existing))
        contact_id = uuid7()
        await session.execute(
            text(
                "INSERT INTO business_contacts (id, tenant_id, position, label, phone_e164) "
                "VALUES (:id, :tid, (SELECT count(*) FROM business_contacts), :label, :phone)"
            ),
            {"id": contact_id, "tid": tenant_id, "label": label, "phone": phone},
        )
    return contact_id


#: The current caller-memory statement accepted for the account, for fixtures that switch
#: memory on with a raw UPDATE rather than through `set_caller_memory`: without it the
#: switch is on and the agent remembers nothing (D-900). Bind `tid`.
ACCEPT_CALLER_MEMORY_STATEMENT = text(
    "UPDATE organizations SET caller_memory_attested_at = "
    "COALESCE(caller_memory_attested_at, now()), caller_memory_attestation_version = "
    f"{CALLER_MEMORY_ATTESTATION_VERSION} WHERE id = :tid"
)


async def insert_caller_memory(
    tenant_id: uuid.UUID,
    agent_id: uuid.UUID,
    *,
    phone: str,
    fact: str,
    occurred_at: datetime | None = None,
    source_call_id: uuid.UUID | None = None,
) -> None:
    """One `caller_memories` row as the retired store wrote it (D-973): nothing in the code
    writes one now, and the erasure, expiry and export of existing rows are still tested."""
    from apps.api.compliance.caller_ref import active_caller_ref
    from apps.api.db.base import uuid7
    from apps.api.db.session import tenant_session

    handle = active_caller_ref(tenant_id, phone)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO caller_memories (id, tenant_id, agent_id, subject_ref, "
                "subject_ref_kek_id, fact, source_call_id, occurred_at, created_at, "
                "updated_at) VALUES (:id, :tid, :aid, :ref, :kek, :fact, :call, :at, "
                "now(), now())"
            ),
            {
                "id": uuid7(),
                "tid": tenant_id,
                "aid": agent_id,
                "ref": handle.ref,
                "kek": handle.kek_id,
                "fact": fact,
                "call": source_call_id,
                "at": occurred_at or datetime.now(UTC),
            },
        )
        await session.commit()


async def accept_agreements(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID | None = None,
    *,
    kyc_and_pledge: bool = True,
    business_profile: bool = True,
) -> None:
    """Record the four blocking legal acceptances an operating tenant now has to have —
    and, unless `kyc_and_pledge=False`, the verified KYC and current no-cold-calls pledge
    D-692 made part of the same "may this tenant operate outbound" set. The tests whose
    subject is a KYC or pledge refusal pass False.

    Since migration a9d4e70c31b8, `legal.service.agreements_blocker` refuses the dial
    gate, both campaign gates and the agent publish path for an organisation that has not
    accepted the Terms, the Privacy Policy, the DPA and the Acceptable Use Policy at their
    current version. Fixtures written before that rule build a tenant that CANNOT lawfully
    operate, so a test about something else — whose wallet is empty, which header the
    dialler presents, who may call the publish route — fails on a gate it is not about,
    and the refusal it reports is the wrong one.

    Exactly the shape and exactly the argument of `arm_agent_for_outbound` above: it does
    NOT soften the gate, it supplies the missing fact, and it goes through
    `record_acceptance`, so a fixture can never store a version or a wording the client's
    own console would be refused for sending.

    `user_id` IS OPTIONAL AND THE DEFAULT IS NOT A SHORTCUT. An acceptance names a PERSON,
    and most fixtures here build a tenant with no member at all because the surface under
    test does not need one. So this resolves the tenant's OWN owner when it has one, and
    falls back to a stand-in person when it does not — see `_owner_of` for why the
    stand-in gets no membership. Pass the id explicitly whenever the test asserts anything
    about WHO signed.

    Idempotent in effect rather than in rows: the ledger is append-only, so re-accepting
    appends and `latest_acceptances` still resolves to the same verdict.
    """
    from apps.api.db.session import tenant_session
    from apps.api.legal import catalogue, statements
    from apps.api.legal import service as legal_service

    if user_id is None:
        user_id = await _owner_of(tenant_id)
    async with tenant_session(tenant_id) as session:
        for slug in catalogue.BLOCKING_SLUGS:
            spec = catalogue.document(slug)
            assert spec is not None, slug
            await legal_service.record_acceptance(
                session,
                tenant_id=tenant_id,
                slug=slug,
                version=spec.current_version,
                statement_version=statements.statement_version(),
                user_id=user_id,
            )
    if kyc_and_pledge:
        await verify_kyc_and_pledge_for_tests(tenant_id)
    # D-695: an agent goes live only once the business profile holds what it needs. A
    # profile the test already wrote is kept; a test about that gate passes False.
    if business_profile:
        await seed_business_profile(tenant_id, replace=False)


async def mark_paid_for_tests(tenant_id: uuid.UUID) -> None:
    """Make the account one that has made its first payment (D-697), so a trial given to it is
    the D-536 billing gift rather than a test-calls-only trial. Stamped directly rather than
    through `on_payment_credited`, which would also owe a voice workspace."""
    from apps.api.db.session import tenant_session

    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE organizations SET first_paid_at = now(), first_paid_via = 'manual_topup' "
                "WHERE id = :tid AND first_paid_at IS NULL"
            ),
            {"tid": tenant_id},
        )


async def fund_wallet(tenant_id: uuid.UUID, amount_inr: str = "10000.00") -> None:
    """Put credit in a tenant's wallet, so a test about something else is not refused
    `no_credits`.

    **WHY SO MANY FIXTURES SUDDENLY NEED THIS (D-521).** Every account used to be created
    `managed` — invoiced against a retainer, with `credits_exhausted` returning False for
    it — so a fixture that never mentioned money dialled happily on a wallet it did not
    have. `prepaid` is the default now, so an unfunded tenant is a tenant whose OUTBOUND
    dialling is correctly refused, and a dispatch test that never speaks of credit gets
    `no_credits` in place of the answer it is about.

    Exactly the shape and exactly the argument of `accept_agreements` above: it does NOT
    soften the gate, it supplies the missing fact. And it is the reason the fixtures were
    funded rather than pinned back to `plan_tier="managed"` — a suite that exercises
    dispatch only on the invoiced motion is a suite that stops testing the motion the
    product actually sells, which is how the credits screen came to be verified by nobody.
    A test whose SUBJECT is the invoiced motion still names `managed` explicitly, and
    should.

    `reason="topup"` because that is what this is: money arriving before any call. Append
    only, like every entry on this ledger, so calling it twice adds credit twice rather
    than resetting a balance.
    """
    from apps.api.billing.service import record_entry
    from apps.api.db.session import tenant_session

    async with tenant_session(tenant_id) as session:
        await record_entry(
            session,
            tenant_id=tenant_id,
            delta=Decimal(amount_inr),
            reason="topup",
            ref=f"fixture-{uuid.uuid4().hex}",
        )
        # Money arriving is the account's first payment (D-697): a funded fixture is a PAID
        # account, so a trial given to it is the D-536 billing gift and not a test-calls-only
        # trial. Stamped directly rather than through `on_payment_credited`, which would also
        # owe a voice workspace this fixture does not want.
        await session.execute(
            text(
                "UPDATE organizations SET first_paid_at = now(), first_paid_via = 'manual_topup' "
                "WHERE id = :tid AND first_paid_at IS NULL"
            ),
            {"tid": tenant_id},
        )


async def purge_platform_list_rates() -> None:
    """Remove every row from `platform_list_rates`, as the OWNER (D-492).

    **A CONFIG TEST NOW WRITES AN APPEND-ONLY LEDGER, AND MUST CLEAN UP AFTER ITSELF.**
    `PUT /v1/ops/config/self_serve_inr_per_min` records the new price into
    `platform_list_rates` in the same transaction as the `platform_settings` row it dates,
    so a suite that exercises that route leaves a PUBLISHED RATE behind. One stray row
    stops `billing/list_rates.self_serve_rate_at` falling back to the `Settings` value, and
    every other prepaid-money suite on this shared database then prices its minutes at a
    figure a config test typed (measured: `spend_attribution_test` reading ₹72.50 where it
    expects ₹50.00, from a `7.25` left by `platform_config_routes_test`).

    The table is append-only ON PURPOSE, so only the owner can do this, and only with the
    triggers momentarily off. `ENABLE TRIGGER` is not the inverse of `DISABLE` — plain
    ENABLE demotes an `ENABLE ALWAYS` trigger to ORIGIN — so each trigger's mode is read
    first and put back verbatim (the trap `platform_secrets_test` documents).
    """
    from apps.api.core.settings import Settings
    from sqlalchemy.ext.asyncio import create_async_engine

    owner_url = Settings().alembic_database_url
    assert owner_url, "ALEMBIC_DATABASE_URL required: platform_list_rates is append-only"
    engine = create_async_engine(owner_url)
    try:
        async with engine.begin() as conn:
            # BOTH tables, cancellations FIRST (D-550). A withdrawal row left behind keeps
            # suppressing a card instant a later suite happens to reuse, which reads as
            # "the resolution rule is broken" rather than as contamination.
            for table in ("platform_list_rate_cancellations", "platform_list_rates"):
                modes = (
                    await conn.execute(
                        text(
                            "SELECT tgname, tgenabled FROM pg_trigger "
                            "WHERE tgrelid = CAST(:table AS regclass) AND NOT tgisinternal"
                        ),
                        {"table": table},
                    )
                ).all()
                await conn.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))
                await conn.execute(text(f"DELETE FROM {table}"))
                for name, mode in modes:
                    verb = {"A": "ENABLE ALWAYS", "R": "ENABLE REPLICA", "D": "DISABLE"}.get(
                        str(mode), "ENABLE"
                    )
                    await conn.execute(text(f'ALTER TABLE {table} {verb} TRIGGER "{name}"'))
    finally:
        await engine.dispose()


async def _owner_of(tenant_id: uuid.UUID) -> uuid.UUID:
    """This tenant's owner where it has one, and a stand-in person where it does not.

    NO MEMBERSHIP IS CREATED for the stand-in, and that is the deliberate half.
    `legal_acceptances.accepted_by_user_id` references `users` and nothing else, so a
    membership is not needed to make the row valid — and inserting one would put a row in
    a table that other fixtures in this suite COUNT (team screens, directory listings,
    seat maths). A fixture that repairs one gate by moving another test's number is worse
    than the gate it repaired. A test that cares who signed passes the id explicitly.
    """
    from apps.api.db.session import tenant_session, untenanted_session

    async with tenant_session(tenant_id) as session:
        existing = (
            await session.execute(
                text(
                    "SELECT user_id FROM memberships WHERE tenant_id = :t "
                    "AND role = 'owner' ORDER BY created_at LIMIT 1"
                ),
                {"t": tenant_id},
            )
        ).scalar()
    if existing is not None:
        return uuid.UUID(str(existing))

    user_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO users (id, email, name, created_at, updated_at) "
                "VALUES (:id, :email, 'Fixture Owner', now(), now())"
            ),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
    return user_id


if sys.platform == "win32":
    # psycopg's async driver cannot run on Windows' default Proactor loop. pytest-asyncio
    # 1.x deprecates overriding the `event_loop_policy` fixture in favour of this hook,
    # and the policy classes themselves are deprecated from Python 3.14. Defined only on
    # Windows: once the hook exists it parametrises every async test by factory name,
    # which would rename every test id on Linux CI for no change in behaviour.
    def pytest_asyncio_loop_factories(config: pytest.Config, item: pytest.Item) -> dict[str, Any]:
        return {"selector": asyncio.SelectorEventLoop}


@pytest.fixture(autouse=True)
def _own_rate_limit_buckets(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Every test counts into ITS OWN limiter key space.

    THE DEFECT THIS CLOSES. `ASGITransport` gives a request the peer `127.0.0.1` unless a
    test names one, and `client_ip` in `local` reports that peer as the caller — so every
    unauthenticated request in this repo, from every test, in every concurrent run,
    counted into the ONE bucket `calevate:rl:<profile>:client:ip:127.0.0.1`. `bulk_read`
    allows six a minute. A suite of ~4,000 tests sharing one Redis with a second suite on
    the same box therefore fails wherever it happens to land, with a 429 that is
    indistinguishable from the refusal a limiter test is asserting — and every one of
    those tests passes standalone, which is the signature of a suite measuring its
    neighbours instead of its subject. It reproduces in CI under any parallelism:
    pytest-xdist, two jobs sharing one Redis service, or a re-run overlapping its
    predecessor.

    WHAT IS ISOLATED, AND WHAT IS DELIBERATELY NOT. Only the KEY PREFIX moves. The
    profiles, the ceilings, the dimensions, the window arithmetic and the fixed-window
    counter are untouched, so inside one test the limiter behaves exactly as it does in
    production: `tests/rate_limit_behaviour_test.py` still floods a bucket and still gets
    a real 429, and `tenancy/signup.py`'s hourly quota — which shares `consume` — is still
    spent and still fails closed. Giving the suite a bigger allowance was the alternative
    and it is the one thing not on the table: weakening a limit to make tests pass would
    delete the subject (CLAUDE.md hard rules).

    PER TEST, NOT PER SESSION. A session-wide prefix isolates two RUNS from each other and
    leaves ~4,000 tests inside one run still sharing `127.0.0.1` — the larger half of the
    problem. Per test is the granularity at which "what else ran" stops being an input.

    WHY HERE AND NOT IN THE PRODUCTION KEY. A namespace parameter on `KEY_PREFIX` would be
    a production knob that exists for the test suite, and the thing that actually needs
    isolating is a test artefact: real callers do not all arrive from one loopback address.
    `monkeypatch` on the module attribute is read by `consume` at call time, so this is the
    same code path with a different first path segment.

    Keys expire with their window (`_TTL_SLACK_S` past it), so the prefixes do not
    accumulate: the longest-lived are the deliberately hour-long windows a few limiter
    tests set, at a few hundred bytes each.
    """
    from apps.api.core import ratelimit

    monkeypatch.setattr(ratelimit, "KEY_PREFIX", f"{ratelimit.KEY_PREFIX}:t{uuid.uuid4().hex}")
    yield


@pytest.fixture(autouse=True)
def _own_dial_pace(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Every test spaces its Plivo dials on ITS OWN schedule, at the setting's ceiling.

    The schedule is shared through Redis exactly as `_own_rate_limit_buckets` argues for the
    limiter, so a neighbouring test's dials would otherwise make this one wait or refuse. The
    rate is raised because a test that dials a list back to back would spend half a second per
    call at the production default; `tests/plivo_limits_test.py` sets its own rate to assert
    the spacing itself.
    """
    from apps.api.engine import dial_pace

    monkeypatch.setattr(dial_pace, "KEY_PREFIX", f"{dial_pace.KEY_PREFIX}:t{uuid.uuid4().hex}")
    monkeypatch.setattr(get_settings(), "plivo_calls_per_second", 100)
    yield


#: Credentials a library will silently find on the machine — botocore searches the
#: environment and `~/.aws`, and pydantic reads `.env`. A test that needs one must SAY
#: so; see `_no_ambient_credentials`.
AMBIENT_CREDENTIALS = (
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AWS_PROFILE",
)


@pytest.fixture(scope="session", autouse=True)
def _no_ambient_credentials() -> Iterator[None]:
    """Make the machine's credentials invisible to the suite, so local matches CI.

    TWO TESTS PASSED EVERYWHERE AND FAILED IN CI, and both failed the same way: they
    asserted about an environment they had BORROWED rather than one they declared. The
    precedence test used `COHERE_API_KEY` because this repo's `.env` happened to carry
    it. The presign test needed botocore to find an access key, and it found one in an
    exported `AWS_*` or in `~/.aws`. CI has neither, so nine consecutive runs were red —
    and because every guardrail is a later step in the same job, all twelve were
    reported `skipped` for two days.

    Detecting that by grepping test sources was tried and thrown away: it flagged three
    files that merely NAME a credential in an assertion and caught neither real
    offender. So this removes the ambient values instead. Borrowing stops being a
    mistake you can make rather than one we notice afterwards.

    `HOME` is redirected too, because botocore reads `~/.aws/credentials` and
    `~/.aws/config` and would otherwise find a profile the environment no longer names.

    A test that legitimately needs a credential declares it with
    `mock.patch.dict(os.environ, ...)` — which is now the ONLY way to have one, and
    makes the dependency visible in the test that has it.
    """
    # THE VENDOR KEYS ARE STRIPPED TOO, and they arrived through a door the original
    # sweep did not cover: `.env`, not an exported shell variable. A developer who put a
    # real engine key in this repo's `.env` was running a DIFFERENT suite from CI — the
    # readiness tests assert a key is ABSENT, and failed on that machine and nowhere else.
    # Same class as the `COHERE_API_KEY` case this fixture was written for; same fix, one
    # layer wider.
    #
    # DERIVED from the adapters (`engine.all_credential_env_keys`), not retyped: a fourth
    # engine's key is stripped by the code that already exists.
    #
    # AND FROM THE MANAGED SECRET SET, which is the wider door and the one D-410 walked
    # through. `all_credential_env_keys()` covers the ENGINE adapters only, so every
    # non-engine vendor credential was still borrowable from a developer's `.env`. That
    # went unnoticed while the model vendor's credential was a service-account JSON nobody
    # exported; D-410 replaced it
    # with three ordinary strings (`AZURE_OPENAI_RESOURCE`, `AZURE_OPENAI_DEPLOYMENT`,
    # `AZURE_OPENAI_API_KEY`) that a developer MUST set locally to work gates 16f and 20b.
    # With all three present — any two is not enough — `eval_provider_test`'s two
    # refusal tests assert an offline-only provider list and get `['azure', 'offline']`.
    # Green in CI, red on the one machine that is actually doing the vendor work.
    #
    # `manageable_secret_keys()` is the right source rather than a third list: it is
    # already the answer to "which Settings fields are credentials", it is what the ops
    # console seals, and a vendor added tomorrow is stripped by the code that exists.
    from apps.api.core.platform_config import is_secret_key
    from apps.api.core.settings import ENV_ONLY_REASONS, env_var_for
    from apps.api.engine import all_credential_env_keys
    from apps.api.ops.secret_service import manageable_secret_keys

    # The env-only credentials too (the engine intake keys):
    # `manageable_secret_keys()` excludes them by construction, and a real value in a
    # developer's `.env` changes what the adapter and the webhook routes do. And every retired
    # key (`RETIRED_ENV_KEYS`): `Settings()` refuses one, so a line a developer has not yet
    # deleted would fail every test here and none in CI.
    from calevate_shared.config import RETIRED_ENV_KEYS

    stripped = (
        *AMBIENT_CREDENTIALS,
        *RETIRED_ENV_KEYS,
        *all_credential_env_keys(),
        *(env_var_for(key) for key in manageable_secret_keys()),
        *(env_var_for(key) for key in ENV_ONLY_REASONS if is_secret_key(key)),
    )
    saved = {name: os.environ.pop(name, None) for name in stripped}
    saved_home = os.environ.get("HOME")
    empty_home = tempfile.mkdtemp(prefix="calevate-no-aws-")
    os.environ["HOME"] = empty_home
    try:
        yield
    finally:
        for name, value in saved.items():
            if value is not None:
                os.environ[name] = value
        if saved_home is not None:
            os.environ["HOME"] = saved_home
        shutil.rmtree(empty_home, ignore_errors=True)


@pytest.fixture(scope="session", autouse=True)
async def platform_tm_registration_is_live() -> None:
    """This test database's platform is a REGISTERED telemarketer (SEC-COMP §3).

    Migration d7f2a3c9b410 gave `platform_state` Calevate's own DLT telemarketer
    registration and seeded it `not_registered` — the honest value, since R-01 is
    exactly that our TM registration is still being obtained — and
    `campaigns.service.launch_blockers` now refuses EVERY tenant's campaign while it is
    not live. That is the point of the blocker: a campaign dialled without it is not a
    client with a paperwork gap, it is Calevate dialling India's network as an
    unregistered telemarketer.

    It is therefore a fact every launch test needs and none of them can invent per
    tenant, because there is exactly one row for the whole platform. Supplied HERE,
    once, rather than in each suite's fixtures: the fixtures that already supply the
    per-tenant PE registration cannot supply a global one without every file writing
    the same row, and a suite that forgot would fail depending on which other suite had
    run first on the shared database.

    This SUPPLIES the fact; it does not soften the gate. Production still has to record
    the registration through the audited ops surface
    (`POST /v1/ops/platform/tm-registration`), and `tests/tm_registration_test.py`
    proves the refusal is real by taking the fact away again — inside a transaction it
    rolls back, so no other pytest process ever sees a platform that cannot dial.

    Concurrency: idempotent, one UPDATE, and only ever in the PERMISSIVE direction. The
    predicate makes it a no-op on every run after the first, so concurrent suites do
    not queue on the row, and nothing here can halt another run's dialling.
    """
    async with untenanted_session() as session:
        await session.execute(
            text(
                "UPDATE platform_state SET tm_registration_status = 'active', "
                "tm_id = COALESCE(tm_id, 'TM-TEST-0000000001'), "
                "tm_registered_at = COALESCE(tm_registered_at, :reg), "
                "tm_verified_at = now() "
                "WHERE id = 1 AND tm_registration_status <> 'active'"
            ),
            {"reg": datetime.now(UTC) - timedelta(days=365)},
        )


@pytest.fixture(scope="session", autouse=True)
async def platform_offers_voices() -> None:
    """This test database's platform has SYNCED its voice catalogue and ENABLED it (D-588).

    The same class of fact as `platform_tm_registration_is_live` above, supplied for the
    same three reasons — one row set for the whole platform, no per-tenant fixture can
    invent it, and a suite that forgot would pass or fail depending on run order.

    It is needed at all because D-588 deleted the compiled catalogue. "What voices does this
    platform offer" is now a property of a DEPLOYMENT (cached rows plus an operator's
    `curation_state`), and a test database is a deployment with nobody at its console. See
    `tests/voice_fixture.py` for where the nine ids come from and why they live in the test
    tree rather than in `apps/`.

    It SUPPLIES the fact and softens no gate: offerability's other three grounds are
    untouched, and the suites that care take these rows away again inside their own
    transactions to assert the empty-catalogue behaviour directly.
    """
    from apps.api.agents.voice_sync import load_voice_catalogue
    from tests.voice_fixture import platform_can_speak, seed_platform_voices

    await seed_platform_voices()
    # Attests the Studio voice price, which a real operator does before any Studio voice
    # may be offered (hard rule 7); it softens no gate.
    platform_can_speak()
    async with untenanted_session() as session:
        await load_voice_catalogue(session)


@pytest.fixture(autouse=True)
def _tts_price_reader_is_restored() -> Iterator[None]:
    """Every test starts from the price reader `platform_offers_voices` installed.

    `voice_offer.install_tts_price_reader` rebinds PROCESS state, exactly as the catalogue
    snapshot below does, and several suites install their own predicate (or uninstall it, to
    exercise the cold default) to drive an offerability arm. Without this the next test in
    the same worker inherits a platform that has attested nothing, on which no Studio voice
    is offerable. That failure lands in the test that runs next, never in the one that
    caused it.
    """
    from apps.api.agents import voice_offer
    from tests.voice_fixture import FIXTURE_TTS_PRICE_READER

    yield
    if voice_offer._price_reader is not FIXTURE_TTS_PRICE_READER:
        voice_offer.install_tts_price_reader(FIXTURE_TTS_PRICE_READER)


@pytest.fixture(autouse=True)
def _voice_catalogue_snapshot_is_restored() -> Iterator[None]:
    """Every test starts from the catalogue the fixture above installed.

    `voices.install_voice_catalogue` rebinds PROCESS state, and several suites install their
    own catalogue (or the empty one) to exercise a branch. Without this, the next test in the
    same worker inherits it — the cross-test leak that is invisible in the failing test and
    fatal in the one that runs after it.

    A pure rebind from a tuple already in memory, NOT a re-read of the database: it runs
    before every test in the suite, and D-29 exists because several of these suites are
    speed-dependent.
    """
    from apps.api.agents.voices import catalogue, install_voice_catalogue

    installed = catalogue()
    yield
    if catalogue() is not installed:
        install_voice_catalogue(installed or None)


# --- the object store, faked -------------------------------------------------------
#
# HERE rather than in one suite, because three of them now need it and a second copy is
# where the drift starts. It moved out of `tests/delivery_body_retention_test.py` when the
# retention sweep and the DPDP erasure gained arms that delete RECORDING objects: before
# that, `calls.recording_url` was cleared by a bare UPDATE and no retention test had ever
# needed a bucket.
#
# Faked rather than pointed at MinIO, for the reason that suite already gave: local MinIO
# may not be running (it is not, on this machine, and CI has none), and a suite that SKIPS
# proves nothing about whether an erasure erases. `_no_ambient_credentials` above means an
# unfaked call raises `NoCredentialsError` — loudly, never silently passing — so a test
# that needs the store has to say so by taking this fixture.
#
# Deliberately NOT autouse: a handful of tests assert the FAILURE path, and a fake that
# quietly worked everywhere would turn "the object store is down" into an unreachable
# branch. Ask for it, and set `.fail` when you want the outage.

# ruff: noqa: N803 — boto3's keyword arguments are PascalCase (`Bucket`, `Key`, `Body`,
# `Delete`, `Prefix`). A fake that renamed them would not be callable by the code under
# test, which is the only reason it exists.


class FakeS3:
    """An S3 that lives in a dict and can be told to stop working."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        #: Multipart uploads begun and not finished: each key's parts by number.
        self.uploads: dict[str, dict[int, bytes]] = {}
        #: When this store says each object was written. A REAL store reports
        #: `LastModified` on every listed object and `storage.objects_under` carries it.
        #: Keys planted directly into `objects` get NO entry here, so "age unknown" is a
        #: state a test can produce.
        self.written_at: dict[str, datetime] = {}
        self.fail = False

    def _check(self) -> None:
        if self.fail:
            raise ClientError(
                {"Error": {"Code": "ServiceUnavailable", "Message": "down"}}, "Operation"
            )

    def put_object(self, *, Bucket: str, Key: str, Body: bytes, **_: Any) -> dict[str, Any]:
        self._check()
        self.objects[Key] = Body
        self.written_at[Key] = datetime.now(UTC)
        return {}

    def create_multipart_upload(self, *, Bucket: str, Key: str, **_: Any) -> dict[str, Any]:
        self._check()
        self.uploads[Key] = {}
        return {"UploadId": f"upload-{Key}"}

    def upload_part(
        self, *, Bucket: str, Key: str, UploadId: str, PartNumber: int, Body: bytes
    ) -> dict[str, Any]:
        self._check()
        self.uploads[Key][PartNumber] = Body
        return {"ETag": f"etag-{PartNumber}"}

    def complete_multipart_upload(
        self, *, Bucket: str, Key: str, UploadId: str, MultipartUpload: dict[str, Any]
    ) -> dict[str, Any]:
        self._check()
        sent = self.uploads.pop(Key)
        assert [(p["PartNumber"], p["ETag"]) for p in MultipartUpload["Parts"]] == [
            (number, f"etag-{number}") for number in sorted(sent)
        ]
        return self.put_object(
            Bucket=Bucket, Key=Key, Body=b"".join(sent[number] for number in sorted(sent))
        )

    def abort_multipart_upload(self, *, Bucket: str, Key: str, UploadId: str) -> dict[str, Any]:
        self._check()
        self.uploads.pop(Key, None)
        return {}

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        self._check()
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey", "Message": "gone"}}, "GetObject")
        return {"Body": io.BytesIO(self.objects[Key])}

    def head_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        self._check()
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "404", "Message": "gone"}}, "HeadObject")
        return {"ContentLength": len(self.objects[Key])}

    def generate_presigned_url(self, operation: str, **_: Any) -> str:
        return f"https://store.example.test/{operation}"

    def delete_objects(self, *, Bucket: str, Delete: dict[str, Any]) -> dict[str, Any]:
        self._check()
        for item in Delete["Objects"]:
            self.objects.pop(item["Key"], None)
            self.written_at.pop(item["Key"], None)
        return {}

    def get_paginator(self, name: str) -> Any:
        store = self

        class _Paginator:
            def paginate(self, *, Bucket: str, Prefix: str) -> Iterator[dict[str, Any]]:
                store._check()
                keys = sorted(key for key in store.objects if key.startswith(Prefix))

                def _row(key: str) -> dict[str, Any]:
                    stamp = store.written_at.get(key)
                    # The field is ABSENT rather than null when unknown, which is what a
                    # store that does not report it looks like on the wire.
                    return {"Key": key} if stamp is None else {"Key": key, "LastModified": stamp}

                # Two pages, so a caller that reads only the first is caught.
                yield {"Contents": [_row(key) for key in keys[:1]]}
                yield {"Contents": [_row(key) for key in keys[1:]]}

        return _Paginator()


@pytest.fixture
def s3(monkeypatch: pytest.MonkeyPatch) -> FakeS3:
    fake = FakeS3()
    monkeypatch.setattr(storage, "_client", lambda: fake)
    return fake


# --- reserved test domains resolve, so the egress guard can judge them ---------------
#
# `egress_guard.assert_public_http_url` RESOLVES a webhook host and judges the address,
# because the spelling of an IP is the attacker's to choose and the resolver's answer is
# not (see that module for the bypass classes). Every fixture URL in this suite is under
# an RFC 2606 / RFC 6761 reserved name — `crm.example`, `down.example.invalid`,
# `accounts.example.test` — which are guaranteed NEVER to resolve, precisely so tests
# cannot reach a real host by accident.
#
# So the suite needs an answer for them, and the two obvious ones are both wrong: real
# DNS makes the suite fail on an offline laptop and on any CI box with a wildcard
# resolver, and exempting reserved names inside the guard would put a bypass in the
# shipped code "for testing", which hard rule 5 forbids in exactly these words.
#
# This substitutes the RESOLVER — the seam the guard has for it — and nothing else. The
# guard still parses the URL, still calls out for an address, still classifies what comes
# back, still checks the port. A test that wants a different answer (a private address, a
# rebinding sequence) patches this same function again with a function-scoped
# `monkeypatch`, which takes precedence and is undone per test.
#: The RFC 2606 §2 reserved TLDs and the §3 second-level names, matched as whole labels.
#: `localhost` is NOT here on purpose: it must keep resolving to 127.0.0.1, because the
#: guard's local exemption is one of the things under test.
_RESERVED_TEST_NAMES = (
    "example",
    "invalid",
    "test",
    "example.com",
    "example.net",
    "example.org",
)

#: A real, globally routable address (example.com's). Not 192.0.2.0/24 or 198.51.100.0/24
#: — the TEST-NET blocks that look like the obvious choice are `is_private` in Python's
#: `ipaddress`, so every fixture endpoint would be refused by the guard under test.
PUBLIC_TEST_ADDRESS = "93.184.215.14"


def _is_reserved_test_host(host: str) -> bool:
    # Whole-label suffix match: `notexample.com` is somebody's real domain and must not
    # be captured by a substring test.
    lowered = host.lower().rstrip(".")
    return any(lowered == name or lowered.endswith(f".{name}") for name in _RESERVED_TEST_NAMES)


@pytest.fixture(scope="session", autouse=True)
def _reserved_test_domains_resolve() -> Iterator[None]:
    import httpcore
    from apps.api.integrations import egress_guard

    real = egress_guard.resolve_addresses
    real_backend = egress_guard.socket_backend

    async def resolve(host: str, port: int) -> tuple[str, ...]:
        if _is_reserved_test_host(host):
            return (PUBLIC_TEST_ADDRESS,)
        return await real(host, port)

    class _NoFixtureSockets(httpcore.AsyncNetworkBackend):
        """`egress_client` connects to the address it resolved, so a fixture name would now
        reach the real host behind PUBLIC_TEST_ADDRESS. It is refused as the unresolvable
        name it really is, which is what the suite saw before connections were pinned."""

        def __init__(self) -> None:
            self._inner = real_backend()

        async def connect_tcp(self, host: str, port: int, **kwargs: Any) -> Any:
            if host == PUBLIC_TEST_ADDRESS:
                raise httpcore.ConnectError("reserved test name: no socket is opened")
            return await self._inner.connect_tcp(host, port, **kwargs)

        async def sleep(self, seconds: float) -> None:
            await self._inner.sleep(seconds)

    patch = pytest.MonkeyPatch()
    patch.setattr(egress_guard, "resolve_addresses", resolve)
    patch.setattr(egress_guard, "socket_backend", _NoFixtureSockets)
    try:
        yield
    finally:
        patch.undo()


# --------------------------------------------------------------------------------------
# THE IST MONTH BOUNDARY IS PINNED, BECAUSE THE SUITE IS NOT ALLOWED TO CARE WHAT TIME IT IS
# --------------------------------------------------------------------------------------
#
# `ai_quota.read_ai_quota` asks `month_is_ending(period)` with NO `now=`, so it reads the
# clock; inside the last `LAST_SALEABLE_MINUTES` of an IST month it answers a tenant past
# its allowance with `ai_extra_month_ending` ("the allowance comes back within the hour")
# instead of `ai_quota_exceeded`, and `extra_state` with `month_ending` instead of
# `not_at_ceiling`. Both are CORRECT product behaviour — the specific sentence is the
# better one to show a person — so this fixture does not change the product. What it fixes
# is that a test about a CEILING was being answered by the CALENDAR.
#
# THIS COST A FULL RELEASE GATE. On 31 Aug 2026 a 42-minute `make coverage-ratchet` rolled
# across 00:00 IST mid-run and came back `27 failed` across five files, in the middle of a
# 48-commit release — 27 things that looked exactly like regressions and were not one. The
# window is real, it is one hour every month, and the next one is 30 Sep.
#
# WHY A DELEGATING WRAPPER RATHER THAN `lambda: False`. `ai_quota_test` deliberately probes
# the boundary itself, and it does so the honest way — by passing an explicit `now=`
# (`month_is_ending("2026-08", now=last_day.replace(hour=23, minute=1)) is True`). A blunt
# stub would silently turn those assertions into tautologies, which is a worse defect than
# the one being fixed: the boundary would stop being tested at all. So an explicit `now=`
# still reaches the real implementation and still tests the real edge; only the IMPLICIT
# clock read — the one no test can control and none of them means to exercise — is pinned.
#
# Autouse and unconditional: a test that wants the boundary asks for it by argument, and
# every other test should be unable to notice what day it is.
@pytest.fixture(autouse=True)
def _ist_month_boundary_is_pinned(monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.api.billing import ai_quota

    real = ai_quota.month_is_ending

    def _pinned(month: str, *, now: datetime | None = None) -> bool:
        # An explicit instant is a test that MEANS to sit on the edge — answer honestly.
        if now is not None:
            return bool(real(month, now=now))
        # An implicit read is the clock leaking in. Mid-month, always.
        return False

    monkeypatch.setattr(ai_quota, "month_is_ending", _pinned)


#: The IST day every implicit read of the calling-number declaration's clock sees: before
#: the default enforcement date (17 Nov 2026), as production is while this lands.
A2P_PINNED_TODAY = date(2026, 11, 1)


# The declaration gate (D-941) refuses from a DATE, so without a pin every outbound test that
# records no declaration would start failing on 17 Nov 2026 with no code change. Pinned the
# way the month boundary above is: tests about the gate move the day themselves
# (`tests/a2p_declaration_test.py`), every other test cannot notice what day it is.
@pytest.fixture(autouse=True)
def _a2p_declaration_clock_is_pinned(monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.api.compliance import autodialer

    monkeypatch.setattr(autodialer, "ist_today", lambda: A2P_PINNED_TODAY)


# The dial hold (`engine/outage.py`) is shared state in Redis that two failed dials set for
# up to an hour. A test that fails two dials on purpose would otherwise hold every dial of
# every test after it, and the refusal would land in a suite that has nothing to do with it.
@pytest.fixture(autouse=True)
async def _engine_dial_hold_is_cleared() -> AsyncIterator[None]:
    yield
    from apps.api.core.redis import get_redis
    from apps.api.engine import outage

    try:
        await get_redis().delete(*outage.state_keys())
    except Exception:
        # No Redis in this test's world: nothing was held either.
        return


# A save queues a live apply, and one left pending for the whole platform absorbs every later
# client's save (`live_apply.queue_live_apply`). Nothing walks a run here unless a test does, so
# one module's leftover would decide what another module's save appears to have done.
@pytest.fixture(scope="module", autouse=True)
async def _platform_live_applies_are_closed() -> AsyncIterator[None]:
    yield
    async with untenanted_session() as session:
        await session.execute(
            text(
                "UPDATE live_apply_runs SET status = 'superseded' "
                "WHERE scope = 'platform' AND status = 'pending'"
            )
        )


# --- engine-hosted voices (D-687) ---------------------------------------------------------


@pytest.fixture
async def hosted_rows() -> Any:
    """Hosted catalogue rows written for one test and deleted after it
    (`tests/hosted_voice_fakes.CatalogueRows`): the catalogue is a platform table every
    test shares."""
    from tests.hosted_voice_fakes import CatalogueRows

    store = CatalogueRows()
    try:
        yield store
    finally:
        await store.cleanup()


@pytest.fixture
async def platform_line() -> AsyncIterator[Any]:
    """Set a platform line (`trial_caller_number`, `forwarding_test_second_number`) as a
    committed console row, the way the number paths read it. Patching `get_settings()` does
    not reach them: they read the committed value so a save on another process counts at
    once. Each key it touched is put back as it was afterwards."""
    admin_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                "VALUES (:id, 'Lines', 'superadmin', now(), now())"
            ),
            {"id": admin_id},
        )
    before: dict[str, Any] = {}

    async def store(key: str, e164: str | None) -> None:
        async with untenanted_session() as session:
            if key not in before:
                before[key] = (
                    await session.execute(
                        text("SELECT value, updated_by FROM platform_settings WHERE key = :k"),
                        {"k": key},
                    )
                ).first()
            await _write_platform_line(session, key, e164, admin_id)

    yield store
    async with untenanted_session() as session:
        for key, row in before.items():
            if row is None:
                await _write_platform_line(session, key, None, admin_id)
            else:
                await _write_platform_line(session, key, row[0], row[1])


async def _write_platform_line(
    session: Any, key: str, value: str | None, admin_id: uuid.UUID
) -> None:
    if value is None:
        await session.execute(text("DELETE FROM platform_settings WHERE key = :k"), {"k": key})
        return
    await session.execute(
        text(
            "INSERT INTO platform_settings (key, value, updated_by, note) "
            "VALUES (:k, CAST(:v AS jsonb), :by, 'fixture') ON CONFLICT (key) DO UPDATE "
            "SET value = EXCLUDED.value"
        ),
        {"k": key, "v": json.dumps(value), "by": admin_id},
    )


#: Put one person on an agent's handover list in a test, as the profile writer would: a
#: business contact first, then the agent's selection of it (D-695). Parameters: `:id`
#: (the member row), `:tid`, `:aid`, `:label`, `:phone`, `:pos`.
INSERT_HANDOFF_MEMBER_SQL = (
    "WITH c AS (INSERT INTO business_contacts (id, tenant_id, position, label, phone_e164) "
    "VALUES (gen_random_uuid(), :tid, :pos, :label, :phone) RETURNING id) "
    "INSERT INTO agent_handoff_members "
    "(id, tenant_id, agent_id, contact_id, position, label, phone_e164) "
    "SELECT :id, :tid, :aid, c.id, :pos, :label, :phone FROM c"
)

#: Set the business's opening hours in a test (`:tid`, `:hours` as JSON text or NULL for
#: "not answered"), creating the profile row if there is none.
SET_BUSINESS_HOURS_SQL = (
    "INSERT INTO business_profiles (id, tenant_id, hours) "
    "VALUES (gen_random_uuid(), :tid, coalesce(CAST(:hours AS jsonb), '{}'::jsonb)) "
    "ON CONFLICT (tenant_id) DO UPDATE SET hours = EXCLUDED.hours"
)
