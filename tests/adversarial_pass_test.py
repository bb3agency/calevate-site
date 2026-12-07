"""What the PART 6 adversarial pass broke, pinned so it stays closed.

Everything here is driven the way an attacker would drive it — over HTTP, with valid
credentials of the wrong kind, or with a header spelled a way nobody's client spells it.
Each test names the property it defends rather than the code path it walks.

  1. **IDOR over every `{id}` route in the client path space**, with a NEIGHBOUR's real
     object ids and a valid token. `tests/rls_sweep_test.py` proves the policies exist and
     `tests/realm_boundary_test.py` drives the mutating routes with *invented* uuids; this
     drives them with ids that really do name a row, in another tenant, so a handler that
     read the row before checking the tenant would answer 200 here and nowhere else. A
     second sweep names a neighbour's row in the BODY of a request on the caller's own
     row, the shape a foreign key accepts because PostgreSQL checks it without RLS.

  2. **One credential is one rate-limit bucket.** The per-caller dimension keyed on the
     RAW `Authorization` header, so the same session respelled — case, extra spaces —
     was several callers, unboundedly many with padding.

  3. **A slow identity provider must not stop the process.** CLOSED BY DELETION rather
     than by a fix — D-177 removed the vendor, and with it every network call on the
     authentication path. The finding and why it is no longer expressible are kept in
     place of the tests, because "this class of defect cannot arise here" is the strongest
     form of a passing test and the weakest form of a deleted one.

  4. **The body cap counts bodies that declare no length.** `Transfer-Encoding: chunked`
     walked past a `Content-Length`-only check, and the edge's own ceiling is 25 MiB.

Concurrency: this repo's tests share one Postgres. Everything below is scoped to a
run-unique tenant, and nothing asserts a global count.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta, timezone

import pytest
from apps.api.agents.call_mistakes import LESSONS
from apps.api.core import ratelimit
from apps.api.core.context import bearer_token
from apps.api.core.ratelimit import LimitProfile
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.main import app
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.conftest import create_org_with_receptionist

pytestmark = [pytest.mark.rls]


def _client(peer: str | None = None) -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=app, client=(peer or _address(), 12345)),
        base_url="http://api",
    )


def _address() -> str:
    """A CALL-unique documentation address (RFC 3849). Unique per call so no two tests
    and no two runs share a limiter bucket."""
    return f"2001:db8:{uuid.uuid4().hex[:4]}:{uuid.uuid4().hex[:4]}::1"


async def _make_org() -> dict[str, object]:
    return await create_org_with_receptionist(
        name="Adversarial Clinic",
        slug=f"adv-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )


async def _make_member(tenant_id: uuid.UUID) -> tuple[uuid.UUID, str]:
    """A real `users` row with a real owner membership. Returns (user_id, dev token)."""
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
                "VALUES (:id, :tid, :uid, 'owner', now(), now())"
            ),
            {"id": uuid.uuid4(), "tid": tenant_id, "uid": user_id},
        )
    return user_id, f"dev:client:{user_id}"


# --- 1. IDOR ------------------------------------------------------------------------


SUGGESTION_ID = "0123456789abcdef"
_SUGGESTION: dict[str, object] = {
    "id": SUGGESTION_ID,
    "kind": "new_field",
    "field_key": "facing",
    "field_label": "Facing",
    "values": [],
    "field": {"key": "facing", "label": "Facing", "type": "text"},
    "reason": "The script asks which way the flat faces.",
    "source": "script",
}
_SUGGEST_ON_CAMPAIGN_SQL = (
    "UPDATE campaigns SET field_suggestions = CAST(:s AS jsonb), "
    "field_suggestions_state = 'done' WHERE id = :j"
)
_SUGGEST_ON_LINE_SQL = (
    "UPDATE inbound_lines SET field_suggestions = CAST(:s AS jsonb), "
    "field_suggestions_state = 'done' WHERE id = :j"
)


async def _seed_one_of_everything(tenant_id: uuid.UUID, user_id: uuid.UUID) -> dict[str, str]:
    """One real row of each kind a `{...}` client route addresses.

    Written straight to the tables under the TENANT's own session rather than through the
    API: several of these have their own creation rules (a campaign needs a compliance
    gate, a KB source needs a published agent) and this test is about the READ side. The
    session is `tenant_session`, so every insert is itself subject to the policy under
    test — a row that landed with the wrong `tenant_id` would be refused here rather than
    quietly making the sweep vacuous.
    """
    ids: dict[str, str] = {"user_id": str(user_id)}
    async with tenant_session(tenant_id) as s:
        agent_id = (
            await s.execute(
                text("SELECT id FROM agents WHERE tenant_id = :t LIMIT 1"), {"t": tenant_id}
            )
        ).scalar_one()
        ids["agent_id"] = str(agent_id)
        # A lead-detail suggestion waiting on A's campaign and line (D-889, D-1029), written
        # once both exist below, so accept/dismiss are driven with an id that exists.
        ids["suggestion_id"] = SUGGESTION_ID

        rows: tuple[tuple[str, str, str, dict[str, object]], ...] = (
            (
                "number_id",
                "phone_numbers",
                "(id, tenant_id, agent_id, e164, series, dlt_status, direction) "
                "VALUES (:i, :t, :a, :e164, 'standard', 'registered', 'outbound')",
                {"e164": f"+9180{uuid.uuid4().int % 10**8:08d}"},
            ),
            (
                "lead_id",
                "leads",
                "(id, tenant_id, agent_id, phone_e164, source) "
                "VALUES (:i, :t, :a, '+919000000001', 'manual')",
                {},
            ),
            (
                "call_id",
                "calls",
                # A stored recording and a failed translation, so the download and the
                # retranslate rows below would SUCCEED for the owner: a refusal of the
                # neighbour is then the row's RLS and not "nothing to download/translate".
                # The other party's number too, so Forget this caller would file an erasure
                # for the owner: the neighbour's refusal is then the call row's RLS.
                "(id, tenant_id, agent_id, engine_call_id, direction, status, recording_url, "
                " translation_state, to_e164) VALUES (:i, :t, :a, :engine_call, 'outbound', "
                " 'completed', 'recordings/adversarial.wav', 'failed', '+919000000007')",
                {"engine_call": f"eng-{uuid.uuid4().hex[:10]}"},
            ),
            (
                "campaign_id",
                "campaigns",
                "(id, tenant_id, agent_id, name, classification) "
                "VALUES (:i, :t, :a, 'Adversarial campaign', 'service')",
                {},
            ),
            (
                "view_id",
                "lead_saved_views",
                "(id, tenant_id, user_id, name) VALUES (:i, :t, :u, 'Adversarial view')",
                {},
            ),
            (
                "callback_id",
                "scheduled_callbacks",
                "(id, tenant_id, agent_id, source_execution_id, phone_e164, requested_at, "
                " booked_at) VALUES (:i, :t, :a, :exec, '+919000000004', now() + "
                " interval '1 hour', now())",
                {"exec": f"exec-{uuid.uuid4().hex[:10]}"},
            ),
            (
                "entry_id",
                "dnc_list",
                "(id, tenant_id, phone_e164, scope) VALUES (:i, :t, '+919000000002', 'tenant')",
                {},
            ),
            (
                "webhook_id",
                "inbound_webhooks",
                "(id, tenant_id, source, secret_ref) VALUES (:i, :t, 'website_form', :ref)",
                {"ref": f"secret/{uuid.uuid4().hex[:8]}"},
            ),
            (
                "endpoint_id",
                "outbound_webhooks",
                "(id, tenant_id, kind, events, url) "
                "VALUES (:i, :t, 'webhook', ARRAY['lead.created'], 'https://crm.example/hook')",
                {},
            ),
            (
                "source_id",
                "kb_sources",
                "(id, tenant_id, agent_id, kind, name) "
                "VALUES (:i, :t, :a, 'text', 'Adversarial kb')",
                {},
            ),
            # A typed note (D-893 L7): a text source no upload hangs off.
            (
                "note_id",
                "kb_sources",
                "(id, tenant_id, agent_id, kind, name) "
                "VALUES (:i, :t, :a, 'text', 'Adversarial note')",
                {},
            ),
            (
                "invitation_id",
                "invitations",
                "(id, tenant_id, email, role, token_hash) VALUES (:i, :t, :email, 'staff', :hash)",
                {"email": f"inv-{uuid.uuid4().hex[:6]}@example.com", "hash": uuid.uuid4().hex},
            ),
            (
                "request_id",
                "deletion_requests",
                "(id, tenant_id, phone_e164, scope, requested_at) "
                "VALUES (:i, :t, '+919000000003', 'all', now())",
                {},
            ),
            (
                "gap_id",
                "knowledge_gaps",
                "(id, tenant_id, agent_id, topic_key, topic_label, "
                " example_question_redacted, example_answer_redacted, top_signal, "
                " first_seen_at, last_seen_at) "
                "VALUES (:i, :t, :a, 'pricing', 'Pricing', 'q', 'a', 'dont_know', "
                " now(), now())",
                {},
            ),
            (
                # The Actions tab's per-agent in-call tool. `{tool_id}` names one, so a
                # neighbour's real tool id drives the actions edit/delete/test routes.
                "tool_id",
                "action_tools",
                "(id, tenant_id, agent_id, kind, name, description, config, params) "
                "VALUES (:i, :t, :a, 'custom_api', 'adversarial_tool', 'Adversarial', "
                "CAST('{}' AS jsonb), CAST('[]' AS jsonb))",
                {},
            ),
            (
                # A saved, envelope-encrypted integration credential. `{credential_id}`
                # names one; the sealed columns are empty bytea here because this test
                # never decrypts it — it only proves the neighbour's id is 404 (hard rule 1).
                "credential_id",
                "integration_credentials",
                "(id, tenant_id, kind, label, ciphertext, nonce, dek_wrapped, dek_nonce, "
                " kek_version) "
                "VALUES (:i, :t, 'custom_api', 'Adversarial credential', "
                "'\\x00'::bytea, '\\x00'::bytea, '\\x00'::bytea, '\\x00'::bytea, 1)",
                {},
            ),
            # D-707: one month's platform fee. Opening its payment from a neighbour's
            # session must meet RLS's zero rows before any Razorpay order is created.
            (
                "charge_id",
                "monthly_fee_charges",
                "(id, tenant_id, period, amount, issued_at, grace_ends_at) "
                "VALUES (:i, :t, '2026-08', 999, now(), now() + interval '7 days')",
                {},
            ),
        )
        for key, table, clause, extra in rows:
            row_id = uuid.uuid4()
            await s.execute(
                text(f"INSERT INTO {table} {clause}"),
                {"i": row_id, "t": tenant_id, "a": agent_id, "u": user_id, **extra},
            )
            ids[key] = str(row_id)

        # THE UPLOADED DOCUMENT (D-534). It hangs off the `kb_sources` row seeded above
        # rather than off the tenant directly, so it is inserted after the loop. It matters
        # more than most rows here: `{upload_id}` addresses a client's own uploaded file,
        # and one of its routes hands back a PRESIGNED URL to that file — a leak there is a
        # neighbour reading another business's price list out of object storage, with no
        # further authentication in front of it.
        upload_id = uuid.uuid4()
        await s.execute(
            text(
                "INSERT INTO kb_uploads (id, tenant_id, agent_id, source_id, source_kind, "
                "original_key, original_filename, original_bytes, ingest_status) "
                "VALUES (:i, :t, :a, :s, 'pdf', :key, 'adversarial.pdf', 11, 'received')"
            ),
            {
                "i": upload_id,
                "t": tenant_id,
                "a": agent_id,
                "s": ids["source_id"],
                "key": f"kb-uploads/{tenant_id}/{upload_id}/original.pdf",
            },
        )
        ids["upload_id"] = str(upload_id)

        # A delivery hangs off the endpoint above rather than off the tenant, and that is
        # the point of sweeping it: `webhook_deliveries` carries NO RLS policy of its own
        # (engine webhooks land before a tenant is resolved), so the only thing standing
        # between tenant B and the object key of tenant A's delivered CRM body is the
        # `endpoint_id IN (SELECT id FROM outbound_webhooks)` subquery in
        # `integrations.service.delivery_body_ref`. Every other row here is protected by a
        # policy; this one is protected by a clause somebody has to keep writing.
        delivery_id = uuid.uuid4()
        await s.execute(
            text(
                "INSERT INTO webhook_deliveries "
                "(id, direction, event_type, status, attempts, payload_ref, endpoint_id) "
                "VALUES (:i, 'out', 'lead.created', 'delivered', 1, :ref, :endpoint)"
            ),
            {
                "i": delivery_id,
                "ref": f"deliveries/{uuid.uuid4().hex}.json",
                "endpoint": uuid.UUID(ids["endpoint_id"]),
            },
        )
        ids["delivery_id"] = str(delivery_id)

        # A RECORDED PAYMENT on tenant A's wallet. `{payment_ref}` is the one id in the
        # client path space that is NOT a uuid — it is the provider's payment id (or a
        # bank UTR), which a neighbour could plausibly know or guess, and it addresses the
        # RECEIPT for somebody else's money. Seeded so the sweep drives the route with a
        # real one rather than with a value that would 404 for being nonsense.
        #
        # An INSERT and never an UPDATE: `credit_ledger` is append-only and its trigger
        # refuses anything else (hard rule 4).
        payment_ref = f"pay_adversarial_{uuid.uuid4().hex[:10]}"
        await s.execute(
            text(
                "INSERT INTO credit_ledger "
                "(id, tenant_id, delta, reason, ref, balance_after, occurred_at, created_at) "
                "VALUES (:i, :t, 2500, 'topup', :ref, 2500, now(), now())"
            ),
            {"i": uuid.uuid4(), "t": tenant_id, "ref": payment_ref},
        )
        ids["payment_ref"] = payment_ref

        # D-694: one background job and one action-log row waiting in the Approvals inbox,
        # both tenant A's. The undo, approve and reject routes all lock the row by id, so a
        # neighbour driving them must meet RLS's zero rows (404), never a 409 about state.
        job_id = uuid.uuid4()
        await s.execute(
            text(
                "INSERT INTO copilot_jobs (id, tenant_id, user_id, status, goal, screen_route, "
                "progress, created_at, updated_at) VALUES (:i, :t, :u, 'queued', 'tidy leads', "
                "'/c/{slug}/leads', '[]'::jsonb, now(), now())"
            ),
            {"i": job_id, "t": tenant_id, "u": user_id},
        )
        ids["job_id"] = str(job_id)
        action_id = uuid.uuid4()
        await s.execute(
            text(
                "INSERT INTO copilot_actions (id, tenant_id, actor_user_id, job_id, tool, tier, "
                "status, source, object_type, args_redacted, pending_args, created_at, "
                "updated_at) VALUES (:i, :t, :u, :j, 'dnc_add', 'confirm', 'pending_approval', "
                "'job', 'lead', '{}'::jsonb, '{}'::jsonb, now(), now())"
            ),
            {"i": action_id, "t": tenant_id, "u": user_id, "j": job_id},
        )
        ids["action_id"] = str(action_id)
        # A plan waiting for its one click (D-893 F3).
        plan_id = uuid.uuid4()
        await s.execute(
            text(
                "INSERT INTO copilot_plans (id, tenant_id, user_id, origin, tool, target_type, "
                "args, title, why, lens_text, target_count, excluded_count, exclusions, "
                "estimate_note, plan_hash, status, expires_at, created_at, updated_at) VALUES "
                "(:i, :t, :u, 'pip', 'leads_bulk_update', 'lead', '{}'::jsonb, 'A plan', "
                "'Asked for', 'Every lead', 0, 0, '{}'::jsonb, 'Not known', :h, 'proposed', "
                "now() + interval '1 hour', now(), now())"
            ),
            {"i": plan_id, "t": tenant_id, "u": user_id, "h": "0" * 64},
        )
        ids["plan_id"] = str(plan_id)

        # The business certificate on file. Its download hands back DECRYPTED bytes, so the
        # row has to be invisible to a neighbour before the object is ever read.
        document_id = uuid.uuid4()
        await s.execute(
            text(
                "INSERT INTO kyc_documents (id, tenant_id, slot, kind, object_key, filename, "
                "content_type, size_bytes, sha256, uploaded_by_user_id, payload_nonce, "
                "dek_wrapped, dek_nonce, kek_version, created_at, updated_at) VALUES (:i, :t, "
                "'business', 'gst', :key, 'gst.pdf', 'application/pdf', 10, :sha, :u, "
                "'\\x00'::bytea, '\\x00'::bytea, '\\x00'::bytea, 1, now(), now())"
            ),
            {
                "i": document_id,
                "t": tenant_id,
                "key": f"kyc-documents/{tenant_id}/{document_id}.pdf",
                "sha": "0" * 64,
                "u": user_id,
            },
        )
        ids["document_id"] = str(document_id)

        # A scheduled assistant routine (D-694): editing, running or deleting a neighbour's
        # would act on their account on a schedule they never set.
        routine_id = uuid.uuid4()
        await s.execute(
            text(
                "INSERT INTO copilot_routines (id, tenant_id, user_id, name, instruction, days, "
                "at_minute, enabled, next_run_at, created_at, updated_at) VALUES (:i, :t, :u, "
                "'Adversarial routine', 'tidy leads', 127, 540, false, NULL, now(), now())"
            ),
            {"i": routine_id, "t": tenant_id, "u": user_id},
        )
        ids["routine_id"] = str(routine_id)

        # The healer's client-facing incident and a suggested change (D-701). Restoring a
        # neighbour's line or applying their proposal would change how their calls are
        # answered. The platform incident row they hang off carries no tenant policy.
        heal_id = uuid.uuid4()
        await s.execute(
            text(
                "INSERT INTO heal_incidents (id, dedupe_key, playbook, trigger_code, scope, "
                "tenant_id, agent_id) VALUES (:i, :k, 'agent_line', 'agent_line_broken', "
                "'agent', :t, :a)"
            ),
            {"i": heal_id, "k": f"adversarial:{heal_id}", "t": tenant_id, "a": agent_id},
        )
        incident_id = uuid.uuid4()
        await s.execute(
            text(
                "INSERT INTO heal_client_incidents (id, tenant_id, incident_id, agent_id, kind) "
                "VALUES (:i, :t, :h, :a, 'line_protected')"
            ),
            {"i": incident_id, "t": tenant_id, "h": heal_id, "a": agent_id},
        )
        ids["incident_id"] = str(incident_id)
        proposal_id = uuid.uuid4()
        await s.execute(
            text(
                "INSERT INTO heal_proposals (id, tenant_id, agent_id, incident_id, kind) "
                "VALUES (:i, :t, :a, :h, 'review_knowledge')"
            ),
            {"i": proposal_id, "t": tenant_id, "a": agent_id, "h": heal_id},
        )
        ids["proposal_id"] = str(proposal_id)

        # The teach box and the improvement loop (D-719), a held lead (D-716), and a
        # script version number (D-714). Editing a neighbour's fact or rule would change
        # what their agents say; releasing their held lead would ring their customer.
        teach_rows: tuple[tuple[str, str, dict[str, object]], ...] = (
            (
                "fact_id",
                "INSERT INTO kb_facts (id, tenant_id, text) VALUES (:i, :t, 'Open 9 to 6.')",
                {},
            ),
            (
                "teaching_id",
                "INSERT INTO kb_teachings (id, tenant_id, input_kind, status, words) "
                "VALUES (:i, :t, 'text', 'ready', 'We open at nine.')",
                {},
            ),
            (
                "rule_id",
                "INSERT INTO agent_rule_proposals (id, tenant_id, agent_id, text) "
                "VALUES (:i, :t, :a, 'Always ask for the area.')",
                {"a": agent_id},
            ),
            (
                "case_id",
                "INSERT INTO agent_test_cases (id, tenant_id, agent_id, title, caller_lines, "
                "expected) VALUES (:i, :t, :a, 'Hours', '[\"When do you open?\"]'::jsonb, "
                "'Says nine')",
                {"a": agent_id},
            ),
            (
                "hold_id",
                "INSERT INTO lead_call_holds (id, tenant_id, lead_id, agent_id, source) "
                "VALUES (:i, :t, :l, :a, 'manual')",
                {"a": agent_id, "l": uuid.UUID(ids["lead_id"])},
            ),
            # A finished test run on the agent, the subject of "Improve my agent", which
            # spends the owner's AI allowance — so a neighbour must not reach it.
            (
                "run_id",
                "INSERT INTO agent_test_runs (id, tenant_id, agent_id, status, results) "
                "VALUES (:i, :t, :a, 'done', '[]'::jsonb)",
                {"a": agent_id},
            ),
            # D-855: a heard piece of a neighbour's spoken brief, the owner's own words.
            (
                "recording_id",
                "WITH r AS (INSERT INTO first_runs (id, tenant_id) VALUES (gen_random_uuid(), "
                ":t) RETURNING id) INSERT INTO first_run_recordings (id, tenant_id, "
                "first_run_id, status, language, words) SELECT :i, :t, r.id, 'heard', 'te-IN', "
                "'We sell flats.' FROM r",
                {},
            ),
            # D-746: a published number. Testing a neighbour's would ring their phone.
            (
                "line_id",
                "INSERT INTO forwarded_lines (id, tenant_id, e164, line_kind, carrier, mode, "
                "ring_seconds, attested_at) VALUES (:i, :t, '+919812345678', 'mobile', "
                "'airtel', 'conditional', 20, now())",
                {},
            ),
            # D-781: a file the person attached to Pip. A neighbour reading it would read
            # whatever the owner attached, so its id must name nothing outside the account.
            (
                "file_id",
                "INSERT INTO copilot_uploads (id, tenant_id, user_id, run_started_at, "
                "file_name, stored_type, object_key, status, size_bytes) VALUES (:i, :t, :u, "
                "now(), 'a.txt', 'text/plain', 'copilot-uploads/x/' || :i, 'ready', 1)",
                {"u": user_id},
            ),
            # D-784: a connected WhatsApp account. A neighbour retrying its set-up would
            # spend the owner's key; disconnecting it would delete that key.
            (
                "account_id",
                "INSERT INTO whatsapp_accounts (id, tenant_id, waba_id, onboarding, status) "
                "VALUES (:i, :t, '1' || abs(hashtext(CAST(:i AS text)))::text, 'new', "
                "'connected')",
                {},
            ),
            # D-904: a team address. A neighbour confirming, re-coding, defaulting or removing
            # it would decide who hears this business's callers' numbers.
            (
                "contact_id",
                "INSERT INTO team_alert_contacts (id, tenant_id, channel, address) "
                "VALUES (:i, :t, 'email', 'team-' || CAST(:i AS text) || '@example.com')",
                {},
            ),
            # One spoken turn, so the call has something to put into English.
            (
                "turn_id",
                "INSERT INTO transcript_turns (id, tenant_id, call_id, idx, speaker, text) "
                "VALUES (:i, :t, :c, 0, 'caller', 'Hello')",
                {"c": uuid.UUID(ids["call_id"])},
            ),
        )
        for key, sql, extra in teach_rows:
            row_id = uuid.uuid4()
            await s.execute(text(sql), {"i": row_id, "t": tenant_id, **extra})
            ids[key] = str(row_id)
        # D-936/D-934: a Pip note and a pinned card, each the account's own.
        for key, sql in (
            (
                "note_id",
                "INSERT INTO copilot_notes (id, tenant_id, kind, subject, episode_key, payload) "
                "VALUES (:i, :t, 'good_week', 'week', 'good_week:' || CAST(:i AS text), "
                "'{}'::jsonb)",
            ),
            (
                "pin_id",
                "INSERT INTO dashboard_pins (id, tenant_id, chart, args, title, position) "
                "VALUES (:i, :t, 'calls_by_day', '{}'::jsonb, 'Calls', 0)",
            ),
        ):
            row_id = uuid.uuid4()
            await s.execute(text(sql), {"i": row_id, "t": tenant_id})
            ids[key] = str(row_id)
        # D-937: the owner's own answer, recorded under the `{turn_id}` the sweep already
        # holds, so voting on it from a neighbour reaches a real row.
        await s.execute(
            text(
                "INSERT INTO copilot_answer_outcomes (id, tenant_id, user_id, turn_id, "
                "completed) VALUES (:i, :t, :u, :turn, true)"
            ),
            {"i": uuid.uuid4(), "t": tenant_id, "u": user_id, "turn": uuid.UUID(ids["turn_id"])},
        )
        # How the owner taught the agent to sound, under the `{note_id}` the Pip note already
        # holds (a different table), so retiring it from a neighbour reaches a real row.
        await s.execute(
            text(
                "INSERT INTO agent_voice_notes (id, tenant_id, agent_id, note) "
                "VALUES (:i, :t, :a, 'Speak slowly.')"
            ),
            {"i": uuid.UUID(ids["note_id"]), "t": tenant_id, "a": agent_id},
        )
        # D-940: a live Follow-up and one lead going through it. The run reuses the
        # `{run_id}` the script-test row already holds (a different table, so the same uuid
        # is free), and the rights-desk request (D-944) reuses `{request_id}` the same way, so
        # each route sharing a parameter name is driven with a real row of its own kind.
        follow_up_id, version_id = uuid.uuid4(), uuid.uuid4()
        await s.execute(
            text(
                "INSERT INTO follow_ups (id, tenant_id, name, status, trigger, settings) VALUES "
                "(:f, :t, 'Adversarial follow-up', 'draft', '{\"kind\": \"manual\"}'::jsonb, "
                "'{}'::jsonb)"
            ),
            {"f": follow_up_id, "t": tenant_id},
        )
        await s.execute(
            text(
                "INSERT INTO follow_up_versions (id, tenant_id, follow_up_id, number, steps, "
                "trigger, settings) VALUES (:v, :t, :f, 1, "
                '\'[{"id": "s1", "kind": "end", "goal": true}]\'::jsonb, '
                "'{\"kind\": \"manual\"}'::jsonb, '{}'::jsonb)"
            ),
            {"v": version_id, "t": tenant_id, "f": follow_up_id},
        )
        await s.execute(
            text("UPDATE follow_ups SET status = 'live', live_version_id = :v WHERE id = :f"),
            {"v": version_id, "f": follow_up_id},
        )
        await s.execute(
            text(
                "INSERT INTO follow_up_runs (id, tenant_id, follow_up_id, version_id, lead_id, "
                "phone_e164, status, step_id, trigger_ref) VALUES (:r, :t, :f, :v, :l, "
                "'+919000000001', 'waiting', 's1', 'manual:adversarial')"
            ),
            {
                "r": uuid.UUID(ids["run_id"]),
                "t": tenant_id,
                "f": follow_up_id,
                "v": version_id,
                "l": uuid.UUID(ids["lead_id"]),
            },
        )
        ids["follow_up_id"] = str(follow_up_id)
        # D-992: a written Pip draft on A's campaign, so discarding it from a neighbour
        # reaches a row that exists.
        proposal_id = uuid.uuid4()
        await s.execute(
            text("UPDATE campaigns SET script_proposal = CAST(:p AS jsonb) WHERE id = :c"),
            {
                "p": json.dumps(
                    {
                        "id": str(proposal_id),
                        "status": "ready",
                        "requested_at": datetime.now(UTC).isoformat(),
                    }
                ),
                "c": uuid.UUID(ids["campaign_id"]),
            },
        )
        ids["proposal_id"] = str(proposal_id)
        # The company training's written draft on A, for the same reason.
        training_proposal_id = uuid.uuid4()
        await s.execute(
            text(
                "INSERT INTO company_trainings (id, tenant_id, proposal) "
                "VALUES (:i, :t, CAST(:p AS jsonb)) "
                "ON CONFLICT (tenant_id) DO UPDATE SET proposal = EXCLUDED.proposal"
            ),
            {
                "i": uuid.uuid4(),
                "t": tenant_id,
                "p": json.dumps(
                    {
                        "id": str(training_proposal_id),
                        "status": "failed",
                        "requested_at": datetime.now(UTC).isoformat(),
                    }
                ),
            },
        )
        ids["training_proposal_id"] = str(training_proposal_id)
        # An inbound line on A with a written draft (D-997), so B's every line route is swept.
        line_id, line_proposal_id = uuid.uuid4(), uuid.uuid4()
        await s.execute(
            text(
                "INSERT INTO inbound_lines (id, tenant_id, name, agent_id, script_proposal) "
                "VALUES (:i, :t, 'Adversarial line', :a, CAST(:p AS jsonb))"
            ),
            {
                "i": line_id,
                "t": tenant_id,
                "a": uuid.UUID(ids["agent_id"]),
                "p": json.dumps(
                    {
                        "id": str(line_proposal_id),
                        "status": "ready",
                        "requested_at": datetime.now(UTC).isoformat(),
                    }
                ),
            },
        )
        ids["line_id"] = str(line_id)
        ids["line_proposal_id"] = str(line_proposal_id)
        # D-1039: a saved version of A's campaign script, so restoring it from a neighbour
        # names a row that exists.
        script_version_id = uuid.uuid4()
        await s.execute(
            text(
                "INSERT INTO script_versions (id, tenant_id, campaign_id, script, author, "
                "owner_made, reason) VALUES (:i, :t, :c, '{}'::jsonb, 'owner', true, 'Saved.')"
            ),
            {"i": script_version_id, "t": tenant_id, "c": uuid.UUID(ids["campaign_id"])},
        )
        ids["script_version_id"] = str(script_version_id)
        for sql, job_id in (
            (_SUGGEST_ON_CAMPAIGN_SQL, uuid.UUID(ids["campaign_id"])),
            (_SUGGEST_ON_LINE_SQL, line_id),
        ):
            await s.execute(text(sql), {"j": job_id, "s": json.dumps([_SUGGESTION])})
        await s.execute(
            text(
                "INSERT INTO data_rights_requests (id, tenant_id, kind, channel, subject_ref, "
                "received_at, due_at, status, created_at, updated_at) VALUES (:i, :t, 'access', "
                "'phone', repeat('0', 32), now(), now() + interval '90 days', 'open', "
                "now(), now())"
            ),
            {"i": uuid.UUID(ids["request_id"]), "t": tenant_id},
        )
        ids["version"] = "1"
        # A test's key inside a run: the run id is what a neighbour must not reach.
        ids["key"] = "k1"
        # An API key (D-1047): revoking or renewing a neighbour's would stop or extend their
        # integration.
        api_key_id = uuid.uuid4()
        await s.execute(
            text(
                "INSERT INTO api_keys (id, tenant_id, created_by, name, display_prefix, "
                "secret_sha256, scopes, api_version, expires_at) VALUES (:i, :t, :u, 'k', "
                "'cvk_live_abcd', md5(random()::text) || md5(random()::text), "
                "ARRAY['org:read'], '2026-12-01', "
                "now() + interval '90 days')"
            ),
            {"i": api_key_id, "t": tenant_id, "u": user_id},
        )
        ids["key_id"] = str(api_key_id)
        # A phone-alert device (D-1054): pausing, removing or test-alerting a neighbour's
        # would silence or ping another person's phone.
        device_id = uuid.uuid4()
        await s.execute(
            text(
                "INSERT INTO push_subscriptions (id, tenant_id, user_id, endpoint, p256dh, "
                "auth, label, created_at, updated_at) VALUES (:i, :t, :u, :ep, 'p', 'a', "
                "'Phone', now(), now())"
            ),
            {
                "i": device_id,
                "t": tenant_id,
                "u": user_id,
                "ep": f"https://fcm.googleapis.com/fcm/send/{device_id.hex}",
            },
        )
        ids["device_id"] = str(device_id)
        # A person left out of the campaign (W6.2), so put-back names a real row.
        left_out_id = uuid.uuid4()
        await s.execute(
            text(
                "INSERT INTO campaign_contacts (id, tenant_id, campaign_id, phone_e164, "
                "included, left_out) VALUES (:i, :t, :c, '+919000000008', false, 'added')"
            ),
            {"i": left_out_id, "t": tenant_id, "c": uuid.UUID(ids["campaign_id"])},
        )
        ids["left_out_contact_id"] = str(left_out_id)
    return ids


#: Inside the call-back window (09:00-21:00 IST) and its 30-day horizon whenever the
#: suite runs.
_TOMORROW_NOON_IST = (
    datetime.now(UTC).astimezone(timezone(timedelta(hours=5, minutes=30))).date()
    + timedelta(days=1)
).isoformat() + "T12:00:00+05:30"

#: Routes in `_IDOR_ROUTES` that take a multipart form rather than JSON: a JSON body would be
#: refused as a missing file (422) before the handler reads the id, so the sweep sends this
#: smallest valid upload instead.
_MULTIPART_ROUTES: dict[str, dict[str, tuple[str, bytes, str]]] = {
    "POST /v1/campaigns/{campaign_id}/sources/upload": {
        "file": ("idor-sweep.txt", b"idor sweep", "text/plain"),
    },
}

#: (method, template, body, headers). The body is the SMALLEST one that passes validation,
#: because a 422 would mean the sweep never reached the tenant check — see the assertion
#: below. `headers` is the same argument one step earlier: the two routes that require an
#: `Idempotency-Key` refuse a request without one BEFORE they look at the id, so a sweep
#: that sent none would be asserting 400 on them and proving nothing about tenancy.
_IDOR_ROUTES: tuple[tuple[str, str, dict[str, object], dict[str, str]], ...] = (
    # A NUMBER is the strongest handle in the client realm: it is the identity calls go
    # out under, and `assign` would point one business's number at another's agent — a
    # redirection of live calls, not an information leak.
    ("POST", "/v1/numbers/{number_id}/assign", {"agent_id": str(uuid.uuid4())}, {}),
    # D-693: giving a number up for good. Swept with the engine's workspaces switched on
    # (see the test), so the refusal is the number row's RLS and not the deployment gate.
    ("POST", "/v1/numbers/own/{number_id}/release", {"confirm": True}, {}),
    ("GET", "/v1/agents/{agent_id}", {}, {}),
    ("GET", "/v1/agents/{agent_id}/engine-state", {}, {}),
    ("GET", "/v1/agents/{agent_id}/experiment", {}, {}),
    ("GET", "/v1/agents/{agent_id}/extraction-schema", {}, {}),
    ("GET", "/v1/agents/{agent_id}/known-facts", {}, {}),
    ("GET", "/v1/agents/{agent_id}/call-mistakes", {}, {}),
    # D-985: the owner's Undo of a script fix. `{kind}` is a mistake kind, not an object.
    ("POST", "/v1/agents/{agent_id}/call-mistakes/{kind}/undo", {}, {}),
    ("GET", "/v1/agents/{agent_id}/pending", {}, {}),
    # D-533. The handover list — WHO a caller is put through to. Read is `agents:read` and
    # the write is `org:manage`, so both are reachable with an ordinary client credential,
    # which is exactly the set this sweep is over. It matters more than most rows here in
    # BOTH directions: reading a neighbour's is reading their staff's personal mobiles, and
    # writing one would point another business's escalation at a number of your choosing —
    # which is not an information leak but a redirection of live calls.
    ("GET", "/v1/agents/{agent_id}/handoff", {}, {}),
    (
        "PUT",
        "/v1/agents/{agent_id}/handoff",
        {"enabled": False, "members": []},
        {},
    ),
    # D-513/D-514. The switch is `org:manage` and the two reads are `leads:read`, so all
    # three are reachable with an ordinary client credential — which is exactly the set
    # this sweep exists over. The call-back pair matters more than it looks: the row names
    # a person and the time we are going to telephone them.
    ("PATCH", "/v1/agents/{agent_id}/caller-memory", {"enabled": False}, {}),
    # D-906. Reaching a neighbour's agent would change how it speaks to every caller and
    # republish it.
    ("PATCH", "/v1/agents/{agent_id}/caller-screen", {"enabled": True}, {}),
    # D-843. How a neighbour's Studio voice sounds: a read, a write that reaches their live
    # agent, and a sample spoken on our key. The seeded agent row is the object.
    ("GET", "/v1/agents/{agent_id}/voice-tuning", {}, {}),
    ("PATCH", "/v1/agents/{agent_id}/voice-tuning", {"speed": 1.1}, {}),
    ("POST", "/v1/agents/{agent_id}/voice-tuning/preview", {"speed": 1.1}, {}),
    ("POST", "/v1/agents/{agent_id}/voice-tuning/preview-line", {"text": "Namaste."}, {}),
    # W1.3. A neighbour's line's first words, and a sample spoken on our key.
    ("GET", "/v1/agents/{agent_id}/first-words", {}, {}),
    ("POST", "/v1/agents/{agent_id}/first-words", {"line_id": "{line_id}"}, {}),
    ("GET", "/v1/agents/{agent_id}/voice-notes", {}, {}),
    ("POST", "/v1/agents/{agent_id}/voice-notes", {"note": "Speak slowly."}, {}),
    ("POST", "/v1/agents/{agent_id}/voice-notes/{note_id}/retire", {}, {}),
    # D-586. The two DELIVERY writes that became client-realm when a live agent's voice and
    # call cap stopped needing an operator. Both matter more here than a read would: each
    # RE-PUBLISHES the named agent to the voice platform in the same transaction, so
    # reaching a neighbour's agent would not leak their configuration — it would raise or
    # lower the ceiling on what one of their calls can cost them.
    ("PATCH", "/v1/agents/{agent_id}/call-cap", {"max_call_duration_s": 120}, {}),
    # D-751. Reaching a neighbour's agent would change how long it waits before replying and
    # whether its finished calls stay connected, and billed, until the caller hangs up.
    ("GET", "/v1/agents/{agent_id}/call-handling", {}, {}),
    ("PATCH", "/v1/agents/{agent_id}/call-handling", {"end_call_on_finish": False}, {}),
    # D-904. Who a neighbour's agent tells about its callers, and their team addresses.
    ("GET", "/v1/agents/{agent_id}/team-alert", {}, {}),
    ("PUT", "/v1/agents/{agent_id}/team-alert", {"in_call": False}, {}),
    # D-1040: which of a neighbour's campaign's or line's calls alert.
    ("GET", "/v1/campaigns/{campaign_id}/team-alert", {}, {}),
    ("PUT", "/v1/campaigns/{campaign_id}/team-alert", {}, {}),
    ("GET", "/v1/inbound-lines/{line_id}/team-alert", {}, {}),
    ("PUT", "/v1/inbound-lines/{line_id}/team-alert", {}, {}),
    ("POST", "/v1/team-alerts/contacts/{contact_id}/code", {}, {}),
    ("POST", "/v1/team-alerts/contacts/{contact_id}/verify", {"code": "123456"}, {}),
    ("DELETE", "/v1/team-alerts/contacts/{contact_id}", {}, {}),
    # D-907. Would change a neighbour's agent's silences and raise its longest call.
    ("POST", "/v1/agents/{agent_id}/call-handling/give-callers-time", {}, {}),
    # Whether a neighbour's agent guides callers on screen, and their owner's "Not now".
    ("GET", "/v1/agents/{agent_id}/caller-help", {}, {}),
    ("POST", "/v1/agents/{agent_id}/caller-help/dismiss", {}, {}),
    ("GET", "/v1/callbacks/{callback_id}", {}, {}),
    ("DELETE", "/v1/callbacks/{callback_id}", {}, {}),
    ("PATCH", "/v1/callbacks/{callback_id}", {"at": _TOMORROW_NOON_IST}, {}),
    ("GET", "/v1/calls/{call_id}", {}, {}),
    ("GET", "/v1/calls/{call_id}/callback", {}, {}),
    ("POST", "/v1/calls/{call_id}/callback", {}, {}),
    ("GET", "/v1/calls/{call_id}/recording", {}, {}),
    # Saving the recording is a presigned URL to the audio itself: the neighbour's call
    # must be invisible before any key is read or any link is signed.
    ("GET", "/v1/calls/{call_id}/recording/download", {}, {}),
    # Retranslating spends the owner's AI allowance; the state read is under RLS.
    ("POST", "/v1/calls/{call_id}/translation", {}, {}),
    ("GET", "/v1/calls/{call_id}/transcript/raw", {}, {}),
    # D-885: a test call's live status reads the engine for that call; a neighbour's id
    # must be a 404 before the engine is asked anything.
    ("GET", "/v1/trial/calls/{call_id}", {}, {}),
    ("GET", "/v1/campaigns/{campaign_id}", {}, {}),
    (
        "POST",
        "/v1/campaigns/{campaign_id}/consent-provenance",
        {"source": "existing_customer", "collected_at": "2026-01-01T00:00:00+00:00"},
        {},
    ),
    ("POST", "/v1/campaigns/{campaign_id}/launch", {}, {}),
    ("GET", "/v1/campaigns/{campaign_id}/launch-check", {}, {}),
    ("POST", "/v1/campaigns/{campaign_id}/pause", {}, {}),
    ("POST", "/v1/campaigns/{campaign_id}/recurrence", {"days": [1], "at": "10:00"}, {}),
    ("POST", "/v1/campaigns/{campaign_id}/resume", {}, {}),
    # D-1041: the campaign card's WhatsApp follow-up.
    ("GET", "/v1/campaigns/{campaign_id}/whatsapp-follow-up", {}, {}),
    ("POST", "/v1/campaigns/{campaign_id}/whatsapp-follow-up", {}, {}),
    ("POST", "/v1/campaigns/{campaign_id}/whatsapp-follow-up/switch", {"on": True}, {}),
    ("POST", "/v1/campaigns/{campaign_id}/schedule", {"start_at": "2027-01-01T10:00:00+05:30"}, {}),
    ("DELETE", "/v1/campaigns/{campaign_id}/schedule", {}, {}),
    # The D-773 controls and results. Each would edit, delete, stop, copy, fill, empty or
    # read a neighbour's campaign if the campaign row resolved; every one reads it under the
    # caller's RLS first, so a neighbour's id is invisible and the answer is 404.
    ("PATCH", "/v1/campaigns/{campaign_id}", {"name": "idor sweep"}, {}),
    ("DELETE", "/v1/campaigns/{campaign_id}", {}, {}),
    ("POST", "/v1/campaigns/{campaign_id}/stop", {}, {}),
    ("POST", "/v1/campaigns/{campaign_id}/archive", {}, {}),
    ("POST", "/v1/campaigns/{campaign_id}/restore", {}, {}),
    ("POST", "/v1/campaigns/{campaign_id}/duplicate", {"with_unreached": False}, {}),
    (
        "POST",
        "/v1/campaigns/{campaign_id}/contacts/from-leads",
        {"lead_ids": ["0192f0aa-5555-7000-8000-000000000001"]},
        {},
    ),
    (
        "POST",
        "/v1/campaigns/{campaign_id}/contacts/remove",
        {"contact_ids": ["0192f0aa-5555-7000-8000-000000000002"]},
        {},
    ),
    # `all` rather than ids: the widest write the route makes, every person on the campaign.
    (
        "POST",
        "/v1/campaigns/{campaign_id}/contacts/include",
        {"all": True, "included": False},
        {},
    ),
    ("GET", "/v1/campaigns/{campaign_id}/contacts", {}, {}),
    ("GET", "/v1/campaigns/{campaign_id}/results", {}, {}),
    ("GET", "/v1/campaigns/{campaign_id}/opt-outs", {}, {}),
    ("POST", "/v1/campaigns/{campaign_id}/complaint-review", {"reviewed": True}, {}),
    # The D-992 workspace: the main task, script, sources and Pip's draft, what the calls
    # taught, the opening test, the test call, the campaign's own settings and what it notes.
    # Each reads the campaign under the caller's RLS before anything else.
    ("GET", "/v1/campaigns/{campaign_id}/workspace", {}, {}),
    ("PUT", "/v1/campaigns/{campaign_id}/main-task", {"main_task": "idor sweep"}, {}),
    (
        "PUT",
        "/v1/campaigns/{campaign_id}/script",
        {"script": {}, "expected_digest": "0" * 32},
        {},
    ),
    ("PUT", "/v1/campaigns/{campaign_id}/sources", {"source_ids": []}, {}),
    ("POST", "/v1/campaigns/{campaign_id}/sources/note", {"note": "idor sweep"}, {}),
    (
        "POST",
        "/v1/campaigns/{campaign_id}/sources/link",
        {"url": "https://example.com/idor-sweep"},
        {},
    ),
    ("POST", "/v1/campaigns/{campaign_id}/sources/upload", {}, {}),
    ("GET", "/v1/campaigns/{campaign_id}/test-calls", {}, {}),
    ("DELETE", "/v1/campaigns/{campaign_id}/test-calls/{call_id}", {}, {}),
    ("POST", "/v1/campaigns/{campaign_id}/test-calls/{call_id}/end", {}, {}),
    ("DELETE", "/v1/company-training/proposal/{training_proposal_id}", {}, {}),
    ("PUT", "/v1/campaigns/{campaign_id}/test-numbers", {"numbers": []}, {}),
    ("GET", "/v1/inbound-lines/{line_id}", {}, {}),
    ("PATCH", "/v1/inbound-lines/{line_id}", {"name": "Taken"}, {}),
    ("PUT", "/v1/inbound-lines/{line_id}/sources", {"source_ids": []}, {}),
    ("PUT", "/v1/inbound-lines/{line_id}/actions", {"off": []}, {}),
    ("GET", "/v1/inbound-lines/{line_id}/notes", {}, {}),
    ("PUT", "/v1/inbound-lines/{line_id}/notes", {"fields": []}, {}),
    ("GET", "/v1/inbound-lines/{line_id}/lead-suggestions", {}, {}),
    ("POST", "/v1/inbound-lines/{line_id}/lead-suggestions/check", {}, {}),
    ("POST", "/v1/inbound-lines/{line_id}/lead-suggestions/accept", {"ids": ["0" * 16]}, {}),
    ("POST", "/v1/inbound-lines/{line_id}/lead-suggestions/{suggestion_id}/accept", {}, {}),
    ("POST", "/v1/inbound-lines/{line_id}/lead-suggestions/{suggestion_id}/dismiss", {}, {}),
    ("PUT", "/v1/inbound-lines/{line_id}/script", {"script": {}, "expected_version": 0}, {}),
    ("POST", "/v1/inbound-lines/{line_id}/publish", {}, {}),
    ("POST", "/v1/inbound-lines/{line_id}/proposal", {}, {}),
    ("DELETE", "/v1/inbound-lines/{line_id}/proposal/{line_proposal_id}", {}, {}),
    ("POST", "/v1/inbound-lines/{line_id}/numbers", {"number_id": str(uuid.uuid4())}, {}),
    ("POST", "/v1/inbound-lines/{line_id}/archive", {}, {}),
    ("GET", "/v1/inbound-lines/{line_id}/calls", {}, {}),
    ("GET", "/v1/inbound-lines/{line_id}/callers", {}, {}),
    ("GET", "/v1/inbound-lines/{line_id}/missed-call-back", {}, {}),
    ("PUT", "/v1/inbound-lines/{line_id}/missed-call-back", {"on": True}, {}),
    (
        "POST",
        "/v1/inbound-lines/{line_id}/test-call",
        {"number": "+919000000006"},
        {"Idempotency-Key": "idor-sweep-line-test-call"},
    ),
    ("GET", "/v1/inbound-lines/{line_id}/test-calls", {}, {}),
    ("GET", "/v1/inbound-lines/{line_id}/test-numbers", {}, {}),
    ("GET", "/v1/inbound-lines/{line_id}/diagnosis", {}, {}),
    ("GET", "/v1/inbound-lines/{line_id}/give-callers-time", {}, {}),
    ("PUT", "/v1/inbound-lines/{line_id}/give-callers-time", {"on": False}, {}),
    ("POST", "/v1/campaigns/{campaign_id}/script/proposal", {}, {}),
    (
        "POST",
        "/v1/campaigns/{campaign_id}/script/restore-before-pip",
        {"expected_version_id": None},
        {},
    ),
    ("GET", "/v1/campaigns/{campaign_id}/script/versions", {}, {}),
    ("GET", "/v1/campaigns/{campaign_id}/script/checks", {}, {}),
    # D-1050: a rehearsal and What it is told read the holder under the caller's session.
    ("GET", "/v1/campaigns/{campaign_id}/script/told", {}, {}),
    ("POST", "/v1/campaigns/{campaign_id}/rehearse", {"message": "Hello?"}, {}),
    (
        "POST",
        "/v1/campaigns/{campaign_id}/script/versions/{script_version_id}/restore",
        {"expected_version_id": None},
        {},
    ),
    ("GET", "/v1/inbound-lines/{line_id}/script/versions", {}, {}),
    ("GET", "/v1/inbound-lines/{line_id}/script/checks", {}, {}),
    ("GET", "/v1/inbound-lines/{line_id}/script/told", {}, {}),
    ("POST", "/v1/inbound-lines/{line_id}/rehearse", {"message": "Hello?"}, {}),
    (
        "POST",
        "/v1/inbound-lines/{line_id}/script/restore-before-pip",
        {"expected_version_id": None},
        {},
    ),
    (
        "POST",
        "/v1/inbound-lines/{line_id}/script/versions/{script_version_id}/restore",
        {"expected_version_id": None},
        {},
    ),
    ("POST", "/v1/campaigns/{campaign_id}/script/step-outcomes/rewrite", {}, {}),
    ("DELETE", "/v1/campaigns/{campaign_id}/script/proposal/{proposal_id}", {}, {}),
    # Pip live (24 Nov 2026): a neighbour's draft followed, kept live or cancelled.
    ("GET", "/v1/campaigns/{campaign_id}/script-draft/stream", {}, {}),
    ("POST", "/v1/campaigns/{campaign_id}/script-draft/{proposal_id}/keep-live", {}, {}),
    ("POST", "/v1/campaigns/{campaign_id}/script-draft/{proposal_id}/cancel", {}, {}),
    ("GET", "/v1/inbound-lines/{line_id}/script-draft/stream", {}, {}),
    ("POST", "/v1/inbound-lines/{line_id}/script-draft/{line_proposal_id}/keep-live", {}, {}),
    ("POST", "/v1/inbound-lines/{line_id}/script-draft/{line_proposal_id}/cancel", {}, {}),
    ("GET", "/v1/campaigns/{campaign_id}/questions", {}, {}),
    (
        "POST",
        "/v1/campaigns/{campaign_id}/questions/answer",
        {"topic": "idor sweep", "answer": "idor sweep"},
        {},
    ),
    ("PUT", "/v1/campaigns/{campaign_id}/opening-b", {"opening_b": None}, {}),
    ("GET", "/v1/campaigns/{campaign_id}/insights", {}, {}),
    ("POST", "/v1/campaigns/{campaign_id}/best-hours/apply", {}, {}),
    ("POST", "/v1/campaigns/{campaign_id}/best-hours/undo", {}, {}),
    ("PUT", "/v1/campaigns/{campaign_id}/best-hours/auto", {"on": True}, {}),
    ("PUT", "/v1/campaigns/{campaign_id}/retry-spread", {"on": True}, {}),
    ("POST", "/v1/campaigns/{campaign_id}/opening-test/undo", {}, {}),
    ("POST", "/v1/campaigns/{campaign_id}/opening-practice", {"opening_b": "Hello there"}, {}),
    ("GET", "/v1/campaigns/{campaign_id}/diagnosis", {}, {}),
    ("GET", "/v1/campaigns/{campaign_id}/give-callers-time", {}, {}),
    ("PUT", "/v1/campaigns/{campaign_id}/give-callers-time", {"on": False}, {}),
    (
        "POST",
        "/v1/campaigns/{campaign_id}/test-call",
        {"number": "+919000000005"},
        {"Idempotency-Key": "idor-sweep-campaign-test-call"},
    ),
    ("GET", "/v1/campaigns/{campaign_id}/settings", {}, {}),
    ("PUT", "/v1/campaigns/{campaign_id}/settings", {}, {}),
    ("GET", "/v1/campaigns/{campaign_id}/notes", {}, {}),
    ("PUT", "/v1/campaigns/{campaign_id}/notes", {"fields": []}, {}),
    ("GET", "/v1/campaigns/{campaign_id}/lead-suggestions", {}, {}),
    ("POST", "/v1/campaigns/{campaign_id}/lead-suggestions/check", {}, {}),
    ("POST", "/v1/campaigns/{campaign_id}/lead-suggestions/accept", {"ids": ["0" * 16]}, {}),
    ("POST", "/v1/campaigns/{campaign_id}/lead-suggestions/{suggestion_id}/accept", {}, {}),
    ("POST", "/v1/campaigns/{campaign_id}/lead-suggestions/{suggestion_id}/dismiss", {}, {}),
    ("DELETE", "/v1/dnc/{entry_id}", {}, {}),
    ("POST", "/v1/api-keys/{key_id}/revoke", {}, {}),
    ("POST", "/v1/api-keys/{key_id}/renew", {}, {}),
    # A neighbour's opt-out evidence is the caller's own words; restoring one would put a
    # person who said "do not call me" back on another business's dialling list.
    ("GET", "/v1/dnc/{entry_id}/evidence", {}, {}),
    (
        "POST",
        "/v1/dnc/{entry_id}/restore",
        {"ground": "never_asked", "latest_evidence_id": None},
        {},
    ),
    ("DELETE", "/v1/integrations/endpoints/{endpoint_id}", {}, {}),
    ("POST", "/v1/integrations/endpoints/{endpoint_id}/rotate-secret", {}, {}),
    ("POST", "/v1/integrations/endpoints/{endpoint_id}/test", {}, {}),
    ("POST", "/v1/integrations/endpoints/{endpoint_id}/resume", {}, {}),
    ("PATCH", "/v1/integrations/endpoints/{endpoint_id}", {"events": ["lead.created"]}, {}),
    ("DELETE", "/v1/invitations/{invitation_id}", {}, {}),
    ("POST", "/v1/invitations/{invitation_id}/resend", {}, {}),
    ("DELETE", "/v1/lead-sources/{webhook_id}", {}, {}),
    ("PUT", "/v1/lead-sources/{webhook_id}/mapping", {"mapping": {}}, {}),
    ("POST", "/v1/lead-sources/{webhook_id}/enable", {}, {}),
    ("POST", "/v1/lead-sources/{webhook_id}/meta/redrive", {}, {}),
    ("POST", "/v1/lead-sources/{webhook_id}/meta/setup", {}, {}),
    ("POST", "/v1/lead-sources/{webhook_id}/rotate-secret", {}, {}),
    ("POST", "/v1/lead-sources/{webhook_id}/test", {"payload": {"name": "x"}}, {}),
    ("PATCH", "/v1/leads/views/{view_id}", {}, {}),
    ("DELETE", "/v1/leads/views/{view_id}", {}, {}),
    # The neighbour's view is a Leads one; the Calls routes are scoped by tenant, person
    # and screen, so it must 404 here on all three counts.
    ("PATCH", "/v1/calls/views/{view_id}", {}, {}),
    ("DELETE", "/v1/calls/views/{view_id}", {}, {}),
    ("GET", "/v1/leads/{lead_id}", {}, {}),
    ("PATCH", "/v1/leads/{lead_id}", {}, {}),
    ("GET", "/v1/leads/{lead_id}/timeline", {}, {}),
    ("PATCH", "/v1/members/{user_id}", {"role": "staff", "expected_role": "owner"}, {}),
    # The D-440 lifecycle surface. Every one of these MOVES a neighbour's agent if it
    # resolves, and two of them reach the voice platform, so a miss here is a stranger
    # taking another business's receptionist off its phone line.
    ("PATCH", "/v1/agents/{agent_id}", {"name": "idor sweep"}, {}),
    ("POST", "/v1/agents/{agent_id}/activate", {}, {}),
    ("POST", "/v1/agents/{agent_id}/prepare", {}, {}),
    # D-836/D-841: a neighbour's outcome list rewritten or its AI draft re-queued (and
    # charged to the neighbour's allowance) if the agent id resolved across tenants.
    (
        "PUT",
        "/v1/agents/{agent_id}/call-outcomes",
        {"outcomes": [{"label": "idor sweep", "lead_status": "contacted"}]},
        {},
    ),
    ("POST", "/v1/agents/{agent_id}/call-outcomes/draft", {}, {}),
    ("POST", "/v1/agents/{agent_id}/deactivate", {}, {}),
    ("POST", "/v1/agents/{agent_id}/archive", {}, {}),
    ("POST", "/v1/agents/{agent_id}/restore", {}, {}),
    (
        "POST",
        "/v1/campaigns/{campaign_id}/contacts",
        {"contacts": [{"phone": "+919000000004"}]},
        {},
    ),
    ("GET", "/v1/compliance/deletion-requests/{request_id}", {}, {}),
    ("GET", "/v1/kb/sources/{source_id}/preview", {}, {}),
    (
        "POST",
        "/v1/leads/{lead_id}/call",
        {"agent_id": "{agent_id}"},
        {"Idempotency-Key": "idor-sweep-call"},
    ),
    # Make a call names the person in the BODY: a neighbour's lead, or a neighbour's call
    # to follow up. No `{id}` in the path, so the route walk below does not ask for these.
    (
        "POST",
        "/v1/one-calls",
        {"lead_id": "{lead_id}", "agent_id": "{agent_id}", "reason": "idor sweep"},
        {"Idempotency-Key": "idor-sweep-one-call"},
    ),
    (
        "POST",
        "/v1/one-calls",
        {"call_id": "{call_id}"},
        {"Idempotency-Key": "idor-sweep-one-call-2"},
    ),
    # D-869 swipe actions. Booking a call back and sending a WhatsApp reach a neighbour's
    # customer by phone or message; the follow-up mark and the readiness read are the
    # neighbour's call and agent. Bodies valid, so the refusal is the row, not validation.
    ("PUT", "/v1/calls/{call_id}/follow-up", {"state": "resolved"}, {}),
    (
        "POST",
        "/v1/leads/{lead_id}/callbacks",
        {"at": _TOMORROW_NOON_IST},
        {"Idempotency-Key": "idor-sweep-callback"},
    ),
    ("GET", "/v1/leads/{lead_id}/whatsapp", {}, {}),
    (
        "POST",
        "/v1/leads/{lead_id}/whatsapp",
        {"template_id": str(uuid.uuid4()), "values": []},
        {"Idempotency-Key": "idor-sweep-whatsapp"},
    ),
    ("GET", "/v1/agents/{agent_id}/readiness", {}, {}),
    ("GET", "/v1/agents/{agent_id}/jobs", {}, {}),
    ("DELETE", "/v1/members/{user_id}", {}, {}),
    # Added by the route sweep (D-301): the ONE `{id}` route in the client path space the
    # list above never addressed, and the one with the most to lose — it answers with the
    # unredacted body we POSTed to a CRM, from a table with no RLS policy on it.
    ("GET", "/v1/integrations/deliveries/{delivery_id}/payload", {}, {}),
    # Scoped through `outbound_webhooks` for the same reason (`service.resend_delivery`).
    ("POST", "/v1/integrations/deliveries/{delivery_id}/resend", {}, {}),
    # The call-script builder lane. `{agent_id}` names an agents row; every one resolves it
    # under the caller's RLS (`script_builder._agent_or_404`, `publishing._load`) so a
    # neighbour's agent is invisible → 404. Clearing a script suggestion (D-820) writes
    # without loading the script, so it asserts the agent is visible first (hard rule 1).
    ("GET", "/v1/agents/{agent_id}/script", {}, {}),
    ("POST", "/v1/agents/{agent_id}/script/apply", {}, {}),
    ("POST", "/v1/agents/{agent_id}/script/undo", {}, {}),
    # The Actions lane. The `{agent_id}` routes all gate on `_assert_agent` (RLS) first, so
    # even the `{tool_id}` ones refuse a neighbour's agent at 404 before the tool is touched;
    # the tool is seeded anyway so the neighbour's real tool id drives the path.
    ("GET", "/v1/agents/{agent_id}/actions", {}, {}),
    ("PUT", "/v1/agents/{agent_id}/actions/enabled", {"enabled": False}, {}),
    (
        "POST",
        "/v1/agents/{agent_id}/actions",
        {"kind": "custom_api", "name": "sweep_tool", "description": "d", "config": {}},
        {},
    ),
    (
        "PUT",
        "/v1/agents/{agent_id}/actions/{tool_id}",
        {"kind": "custom_api", "name": "sweep_tool", "description": "d", "config": {}},
        {},
    ),
    ("PUT", "/v1/agents/{agent_id}/actions/{tool_id}/enabled", {"enabled": False}, {}),
    ("DELETE", "/v1/agents/{agent_id}/actions/{tool_id}", {}, {}),
    ("POST", "/v1/agents/{agent_id}/actions/{tool_id}/test", {}, {}),
    # Saved integration credentials. RLS makes a neighbour's row invisible to the UPDATE /
    # DELETE, so both answer 404 (`credentials.rotate_credential` / `delete_credential`).
    (
        "POST",
        "/v1/integrations/credentials/{credential_id}/rotate",
        {"secret": "x", "expected_version": 1},
        # The rotation's step-up string (D-730); a `dev:` token needs only the echo.
        {"X-Confirm-Action": "rotate_credential:{credential_id}"},
    ),
    ("DELETE", "/v1/integrations/credentials/{credential_id}", {}, {}),
    # D-700: the connection check and the per-action run log. RLS hides a neighbour's
    # credential from `resolve_credential` (404), and the log reads `action_invocations`
    # under RLS after the agent is proved this tenant's.
    ("POST", "/v1/integrations/credentials/{credential_id}/test", {}, {}),
    ("GET", "/v1/agents/{agent_id}/actions/{tool_id}/log", {}, {}),
    # The client's own receipt for one payment. The id is a PROVIDER payment id rather
    # than a uuid — the kind of value that appears on a bank statement and in an email —
    # so "a neighbour could not guess it" is not the guarantee here. The guarantee is that
    # `recorded_payments` runs inside `tenant_session`, so the row is invisible to the
    # statement and the answer is a 404 that no handler had to remember to produce.
    ("GET", "/v1/billing/wallet/receipts/{payment_ref}", {}, {}),
    # The knowledge UPLOAD lane (D-534). `/original` is the one to look at twice: it
    # answers with a presigned object-storage URL, which is a bearer credential for a
    # client's own document with nothing else in front of it — so "invisible row, 404"
    # has to hold before the key is ever read, and it does because every one of these
    # resolves the row through `kb_uploads` under the caller's tenant session.
    ("GET", "/v1/kb/uploads/{upload_id}", {}, {}),
    ("GET", "/v1/kb/uploads/{upload_id}/original", {}, {}),
    ("POST", "/v1/kb/uploads/{upload_id}/confirm", {}, {}),
    ("DELETE", "/v1/kb/uploads/{upload_id}", {}, {}),
    # D-893 L8: the stored words of a file, renaming it and reading it again.
    ("GET", "/v1/kb/uploads/{upload_id}/text", {}, {}),
    ("PATCH", "/v1/kb/uploads/{upload_id}", {"name": "Summer prices"}, {}),
    ("POST", "/v1/kb/uploads/{upload_id}/read", {}, {}),
    # A file's call instructions written into the agents' scripts as a suggestion.
    # D-893 L7: a typed note renamed, removed and put back from the knowledge page.
    ("PATCH", "/v1/kb/notes/{note_id}", {"name": "Summer hours"}, {}),
    ("POST", "/v1/kb/notes/{note_id}/remove", {}, {}),
    ("POST", "/v1/kb/notes/{note_id}/restore", {}, {}),
    # D-893 F3: a plan, its targets, and its one click either way.
    ("GET", "/v1/copilot/plans/{plan_id}", {}, {}),
    ("GET", "/v1/copilot/plans/{plan_id}/targets", {}, {}),
    ("POST", "/v1/copilot/plans/{plan_id}/approve", {"plan_hash": "0" * 64}, {}),
    ("POST", "/v1/copilot/plans/{plan_id}/cancel", {}, {}),
    # D-694: the assistant's activity log, Approvals inbox and background jobs. Each locks
    # or reads one row by id under the caller's tenant session and scopes it to the person.
    ("POST", "/v1/copilot/actions/{action_id}/undo", {}, {}),
    ("POST", "/v1/copilot/approvals/{action_id}/approve", {}, {}),
    ("POST", "/v1/copilot/approvals/{action_id}/reject", {}, {}),
    ("GET", "/v1/copilot/jobs/{job_id}", {}, {}),
    ("POST", "/v1/copilot/jobs/{job_id}/cancel", {}, {}),
    ("GET", "/v1/copilot/jobs/{job_id}/events", {}, {}),
    ("GET", "/v1/copilot/approvals/{action_id}/preview", {}, {}),
    ("PATCH", "/v1/copilot/routines/{routine_id}", {"enabled": False}, {}),
    ("DELETE", "/v1/copilot/routines/{routine_id}", {}, {}),
    ("POST", "/v1/copilot/routines/{routine_id}/run", {}, {}),
    ("GET", "/v1/copilot/routines/{routine_id}/runs", {}, {}),
    # D-703: the picker hands back an access token to the connected Google account.
    ("POST", "/v1/integrations/google-sheets/{credential_id}/picker", {}, {}),
    # D-701: the healer's client controls.
    ("POST", "/v1/healer/incidents/{incident_id}/restore", {}, {}),
    ("POST", "/v1/healer/proposals/{proposal_id}/apply", {}, {}),
    ("POST", "/v1/healer/proposals/{proposal_id}/dismiss", {}, {}),
    # The client's own business certificate, decrypted. RLS on `kyc_documents` must leave
    # a neighbour zero rows before the object store is touched.
    ("GET", "/v1/compliance/kyc/documents/{document_id}", {}, {}),
    # Opening the payment for a neighbour's platform fee would put their fee's amount on a
    # Razorpay order this caller pays; RLS must leave zero rows before any order exists.
    ("POST", "/v1/billing/platform-fee/{charge_id}/order", {}, {}),
    # D-714: the script's tests, draft and versions, each resolved through the neighbour's
    # agent under the caller's tenant session.
    ("GET", "/v1/agents/{agent_id}/script/tests", {}, {}),
    ("POST", "/v1/agents/{agent_id}/script/tests", {}, {}),
    # D-823: marking a test wrong and settling its suggestions, both resolved through the run.
    ("POST", "/v1/agents/{agent_id}/script/tests/{run_id}/results/{key}/wrong", {}, {}),
    ("POST", "/v1/agents/{agent_id}/script/tests/{run_id}/improvement/settle", {}, {}),
    ("POST", "/v1/agents/{agent_id}/script/opening-line/put-back", {}, {}),
    ("PUT", "/v1/agents/{agent_id}/script/opening-line", {"opening_line": "Namaskaram"}, {}),
    # D-715: what a lead's calls captured.
    ("GET", "/v1/leads/{lead_id}/captured", {}, {}),
    # W7.2: the team's notes. The lead is read first, so a neighbour's lead is not found
    # whatever note id rides beside it.
    ("POST", "/v1/leads/{lead_id}/notes", {"body": "Call after 6 pm."}, {}),
    (
        "PATCH",
        "/v1/leads/{lead_id}/notes/{note_id}",
        {"body": "Call after 7 pm.", "expected_version": 1},
        {},
    ),
    ("DELETE", "/v1/leads/{lead_id}/notes/{note_id}", {}, {}),
    ("GET", "/v1/calls/{call_id}/notes", {}, {}),
    # D-719: facts, teachings, waiting rules, saved tests and the try-chat.
    ("PATCH", "/v1/kb/facts/{fact_id}", {"text": "Open 10 to 6."}, {}),
    ("DELETE", "/v1/kb/facts/{fact_id}", {}, {}),
    ("GET", "/v1/kb/teach/{teaching_id}", {}, {}),
    (
        "POST",
        "/v1/kb/teach/{teaching_id}/save",
        {"items": [{"kind": "fact", "text": "We open at ten."}]},
        {},
    ),
    ("POST", "/v1/kb/teach/{teaching_id}/discard", {}, {}),
    # D-855: one spoken piece of the brief.
    ("GET", "/v1/first-run/recordings/{recording_id}", {}, {}),
    # D-918: a neighbour's knowledge upload named as a brief document, added or removed.
    ("POST", "/v1/first-run/documents", {"upload_id": "{upload_id}"}, {}),
    ("DELETE", "/v1/first-run/documents/{upload_id}", {}, {}),
    ("GET", "/v1/agents/{agent_id}/test-cases", {}, {}),
    (
        "POST",
        "/v1/agents/{agent_id}/test-cases",
        {"caller_lines": ["When do you open?"], "expected": "Says nine"},
        {},
    ),
    ("DELETE", "/v1/agents/{agent_id}/test-cases/{case_id}", {}, {}),
    ("POST", "/v1/agents/{agent_id}/test-cases/run", {}, {}),
    ("GET", "/v1/calls/{call_id}/test-case-draft", {}, {}),
    ("DELETE", "/v1/calls/{call_id}/test-case-draft/pending", {}, {}),
    (
        "POST",
        "/v1/calls/{call_id}/test-case",
        {"caller_lines": ["When do you open?"], "expected": "Says nine"},
        {},
    ),
    ("POST", "/v1/agents/{agent_id}/try-chat", {"message": "When do you open?"}, {}),
    # D-716: releasing a neighbour's held lead would ring their customer.
    ("POST", "/v1/lead-calling/held/{hold_id}/release", {}, {}),
    ("POST", "/v1/lead-calling/held/{hold_id}/drop", {}, {}),
    # D-746: a neighbour's published number. Each resolves the line under the caller's RLS.
    (
        "PATCH",
        "/v1/forwarding/lines/{line_id}",
        {"line_kind": "mobile", "carrier": "airtel", "mode": "conditional", "ring_seconds": 20},
        {},
    ),
    ("DELETE", "/v1/forwarding/lines/{line_id}", {}, {}),
    # D-781: one person's attached file, read and removed only by its owner.
    ("GET", "/v1/copilot/uploads/{file_id}/content", {}, {}),
    ("DELETE", "/v1/copilot/uploads/{file_id}", {}, {}),
    # D-937: thumbs on an answer only its asker may rate.
    ("PUT", "/v1/copilot/turns/{turn_id}/vote", {"vote": "down"}, {}),
    # D-934: a neighbour's pinned card would show their figures or rearrange their home.
    ("GET", "/v1/copilot/pins/{pin_id}/card", {}, {}),
    ("PATCH", "/v1/copilot/pins/{pin_id}", {"title": "Mine"}, {}),
    ("DELETE", "/v1/copilot/pins/{pin_id}", {}, {}),
    ("POST", "/v1/copilot/pins/{pin_id}/restore", {}, {}),
    # D-936: putting away or acting on a neighbour's note.
    ("POST", "/v1/copilot/notes/{note_id}/dismiss", {}, {}),
    ("POST", "/v1/copilot/notes/{note_id}/acted", {}, {}),
    # D-784: a client's own WhatsApp account, resolved under the caller's RLS.
    ("POST", "/v1/whatsapp/accounts/{account_id}/finish", {}, {}),
    ("POST", "/v1/whatsapp/accounts/{account_id}/disconnect", {}, {}),
    ("GET", "/v1/forwarding/lines/{line_id}/tests", {}, {}),
    (
        "POST",
        "/v1/forwarding/lines/{line_id}/tests",
        {},
        # The test's confirmation, bound to the CALLER's own account.
        {"X-Confirm-Action": "forwarding_test:{caller_slug}"},
    ),
    # D-940: a neighbour's Follow-up read, edited, published, paused, started on leads, or
    # one of its leads stopped. Every one loads the row under the caller's RLS first.
    ("GET", "/v1/follow-ups/{follow_up_id}", {}, {}),
    ("PATCH", "/v1/follow-ups/{follow_up_id}", {"name": "idor sweep"}, {}),
    (
        "PUT",
        "/v1/follow-ups/{follow_up_id}/draft",
        {
            "trigger": {"kind": "manual"},
            "steps": [{"id": "s1", "kind": "end", "goal": True}],
            "settings": {},
        },
        {},
    ),
    (
        "POST",
        "/v1/follow-ups/{follow_up_id}/publish",
        {"expected_updated_at": "2026-01-01T00:00:00+00:00"},
        {},
    ),
    ("POST", "/v1/follow-ups/{follow_up_id}/pause", {}, {}),
    ("POST", "/v1/follow-ups/{follow_up_id}/resume", {}, {}),
    ("POST", "/v1/follow-ups/{follow_up_id}/turn-off", {}, {}),
    (
        "POST",
        "/v1/follow-ups/{follow_up_id}/start",
        {"lead_ids": ["0192f0aa-5555-7000-8000-000000000003"]},
        {},
    ),
    ("GET", "/v1/follow-ups/{follow_up_id}/runs", {}, {}),
    ("GET", "/v1/follow-ups/{follow_up_id}/runs/{run_id}", {}, {}),
    ("POST", "/v1/follow-ups/{follow_up_id}/runs/{run_id}/stop", {}, {}),
    ("GET", "/v1/follow-ups/{follow_up_id}/results", {}, {}),
    # D-943: stretching a neighbour's form consent from seven days to three months.
    ("PUT", "/v1/lead-sources/{webhook_id}/consent-basis", {"consent_basis": "application"}, {}),
    # D-944: answering a neighbour's data-rights request would close their legal clock.
    (
        "POST",
        "/v1/compliance/rights-requests/{request_id}/close",
        {"status": "refused", "outcome": "explained"},
        {},
    ),
    # D-945: a neighbour's script and campaign read through the promotional-wording check.
    ("GET", "/v1/compliance/promo-check/agents/{agent_id}", {}, {}),
    ("GET", "/v1/compliance/call-purpose/campaigns/{campaign_id}", {}, {}),
    # W6.2: a neighbour's left-out list read, added to, or put back on their dialling list.
    ("GET", "/v1/campaigns/{campaign_id}/left-out", {}, {}),
    ("POST", "/v1/campaigns/{campaign_id}/left-out", {"phones": ["+919000000009"]}, {}),
    (
        "POST",
        "/v1/campaigns/{campaign_id}/left-out/put-back",
        {"contact_ids": ["{left_out_contact_id}"]},
        {},
    ),
    # W9.4: what a neighbour's list will cost reads their calls and their rate.
    ("GET", "/v1/campaigns/{campaign_id}/cost-estimate", {}, {}),
    # W6.4: a neighbour's campaign listed as a copy target, or offered a script as a draft.
    # The copy names the neighbour's line as its source too, so neither half resolves.
    ("GET", "/v1/campaigns/{campaign_id}/script/copy-sources", {}, {}),
    (
        "POST",
        "/v1/campaigns/{campaign_id}/script/copy",
        {"kind": "inbound_line", "id": "{line_id}"},
        {},
    ),
    # The smallest readable script, so the refusal is the campaign row and not the text.
    ("POST", "/v1/campaigns/{campaign_id}/script/paste", {"text": "{}"}, {}),
    # D-1054: another person's phone-alert device, paused, removed or sent a test.
    ("PATCH", "/v1/notifications/push/devices/{device_id}", {"pause": "off"}, {}),
    ("DELETE", "/v1/notifications/push/devices/{device_id}", {}, {}),
    ("POST", "/v1/notifications/push/devices/{device_id}/test", {}, {}),
    # W7.3: forgetting a neighbour's caller would erase another business's records.
    ("POST", "/v1/compliance/remembered-callers/{call_id}/forget", {}, {}),
)


async def test_a_neighbours_object_id_is_not_found_and_never_forbidden(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every `{id}` route in the client path space, driven with tenant A's REAL ids and
    tenant B's valid session.

    TWO PROPERTIES, and the second is the one worth having:

      - nothing answers 2xx. That is the security claim.
      - every refusal is **404**, not 403. That is the claim about WHERE the guarantee
        lives. A 403 would mean a Python `if` compared two tenant ids and refused — which
        works until somebody refactors the comparison out. A 404 means the row was not
        visible to the statement at all, i.e. the policy in the database did it, and no
        handler had to remember anything. It is also the honest answer: "that id is not
        yours" and "there is no such id" are the same fact from inside a tenant, and
        distinguishing them would publish the existence of a neighbour's rows.

    A 422 fails too, and deliberately: it means body validation answered before the tenant
    check, so the route was never actually exercised for the property under test.
    """
    # THE OWN-NUMBER ROUTES ANSWER 404 ON A DEPLOYMENT WITHOUT PER-CLIENT WORKSPACES before
    # they read anything, which would make the release row pass this sweep vacuously. With
    # the gate open the 404 can only come from the number row being invisible.
    from apps.api.campaigns import engine_number_routes

    monkeypatch.setattr(engine_number_routes, "engine_has_workspaces", lambda: True)
    # The device test answers `push_unavailable` before it reads the device while phone
    # alerts are not set up; with them on, the 404 can only come from the device row.
    from apps.api.notifications import push

    monkeypatch.setattr(push, "vapid_from", lambda _settings: object())
    org_a, org_b = await _make_org(), await _make_org()
    tenant_a = uuid.UUID(str(org_a["id"]))
    user_a, _token_a = await _make_member(tenant_a)
    _user_b, token_b = await _make_member(uuid.UUID(str(org_b["id"])))
    ids = await _seed_one_of_everything(tenant_a, user_a)
    ids["kind"] = next(iter(LESSONS))

    headers = {"Authorization": f"Bearer {token_b}", "X-Org-Slug": str(org_b["slug"])}
    offenders: list[str] = []
    # One session drives every route, so more than `costly`'s per-client allowance of the
    # weighted ones would answer 429 from the limiter rather than 404 from the row. Each
    # request counts in its own key space (`conftest._own_rate_limit_buckets`' mechanism);
    # the limits themselves are untouched, and the subject here is tenancy.
    prefix = ratelimit.KEY_PREFIX
    async with _client() as http:
        for index, (method, template, body, extra_headers) in enumerate(_IDOR_ROUTES):
            monkeypatch.setattr(ratelimit, "KEY_PREFIX", f"{prefix}:r{index}")
            path = template
            for key, value in ids.items():
                path = path.replace("{" + key + "}", value)
            assert "{" not in path, f"{template}: the sweep has no id for this parameter"

            # A body may also carry an id (`POST /leads/{id}/call` names the agent), and
            # it has to be the NEIGHBOUR's for the same reason the path does.
            # A list of ids too (`put-back` names the people by id).
            def neighbours(v: object) -> object:
                if isinstance(v, list):
                    return [neighbours(item) for item in v]
                return ids.get(v.strip("{}"), v) if isinstance(v, str) else v

            sent = {k: neighbours(v) for k, v in body.items()}
            # A step-up string may name an id too (`rotate_credential:{credential_id}`).
            extra = dict(extra_headers)
            extra = {k: v.replace("{caller_slug}", str(org_b["slug"])) for k, v in extra.items()}
            for key, value in ids.items():
                extra = {k: v.replace("{" + key + "}", value) for k, v in extra.items()}
            upload = _MULTIPART_ROUTES.get(f"{method} {template}")
            if upload is not None:
                response = await http.request(
                    method, path, headers={**headers, **extra}, files=upload
                )
            else:
                response = await http.request(method, path, headers={**headers, **extra}, json=sent)
            payload = response.json() if response.content else {}
            code = (
                str(payload.get("type", "")).rsplit("/", 1)[-1]
                if isinstance(payload, dict)
                else "<ok>"
            )
            if response.status_code != 404 or code != "not_found":
                offenders.append(f"{method} {template} -> {response.status_code} {code}")

    assert not offenders, (
        "a neighbouring tenant's session reached these with real ids, or was refused by "
        f"something other than the row simply not being there: {offenders}"
    )


async def test_the_idor_sweep_is_driving_routes_that_exist() -> None:
    """Non-vacuity. Every template above must still be a mounted route: a renamed path
    would otherwise turn each 404 into a routing 404 and the sweep into a green no-op."""
    from apps.api.core.rbac import iter_api_routes

    mounted = {(method, route.path) for route in iter_api_routes(app) for method in route.methods}
    missing = [f"{m} {t}" for m, t, _b, _h in _IDOR_ROUTES if (m, t) not in mounted]
    assert not missing, f"the sweep addresses routes that no longer exist: {missing}"
    assert len(_IDOR_ROUTES) >= 30, f"only {len(_IDOR_ROUTES)} routes swept"


#: Client-path-space `{id}` routes the sweep deliberately does not drive, and why. The
#: bar is that the id is NOT an object reference a neighbour could name — otherwise the
#: entry is an exemption for the exact case the sweep exists to catch.
_PUBLIC_API_SWEPT_BY_KEY = (
    "the public API takes an API key, never a session, so this sweep's session gets 401 "
    "before any row is read; the same ids are driven with a neighbour's KEY by "
    "`tests/public_api_test.py::test_a_neighbours_key_finds_nothing`, which walks every "
    "`/api/v1/` id route the same way."
)
_NOT_AN_OBJECT_REFERENCE: dict[str, str] = {
    "GET /api/v1/agents/{agent_id}": _PUBLIC_API_SWEPT_BY_KEY,
    "GET /api/v1/calls/{call_id}": _PUBLIC_API_SWEPT_BY_KEY,
    "GET /api/v1/leads/{lead_id}": _PUBLIC_API_SWEPT_BY_KEY,
    "DELETE /api/v1/dnc/{entry_id}": _PUBLIC_API_SWEPT_BY_KEY,
    "GET /api/v1/campaigns/{campaign_id}": _PUBLIC_API_SWEPT_BY_KEY,
    "POST /api/v1/campaigns/{campaign_id}/contacts": _PUBLIC_API_SWEPT_BY_KEY,
    "GET /api/v1/campaigns/{campaign_id}/launch-check": _PUBLIC_API_SWEPT_BY_KEY,
    "POST /api/v1/campaigns/{campaign_id}/launch": _PUBLIC_API_SWEPT_BY_KEY,
    "POST /api/v1/campaigns/{campaign_id}/pause": _PUBLIC_API_SWEPT_BY_KEY,
    "POST /api/v1/campaigns/{campaign_id}/resume": _PUBLIC_API_SWEPT_BY_KEY,
    "POST /api/v1/campaigns/{campaign_id}/stop": _PUBLIC_API_SWEPT_BY_KEY,
    "DELETE /api/v1/webhooks/{webhook_id}": _PUBLIC_API_SWEPT_BY_KEY,
    "GET /v1/campaigns/{campaign_id}/test-numbers": (
        "the saved test numbers are the caller's own account's (`organizations.test_numbers`, "
        "read under its RLS); the campaign id only says which screen asked, and no row of it "
        "is read, so a neighbour's id returns the caller's own list and nothing of theirs."
    ),
    "POST /v1/announcements/{announcement_id}/dismiss": (
        "an announcement is a platform row (no tenant_id, D-869); the dismissal it writes is "
        "the caller's own, under their tenant's RLS, so the id names nothing a neighbour owns."
    ),
    "GET /v1/integrations/oauth/{kind}/connect": (
        "`kind` is one of three provider names (google_calendar, zoho_crm, hubspot), a "
        "Literal the route validates; it names no row anybody owns."
    ),
    "POST /v1/integrations/oauth/{kind}/callback": (
        "`kind` is one of three provider names, a Literal; the row it writes is the "
        "caller's own, under their tenant's RLS."
    ),
    "POST /v1/teach/questions/{key}/answer": (
        "`key` is a topic key such as `pricing`, the same word in every account; the gaps it "
        "closes and the row it writes are read and written under the caller's tenant RLS, so "
        "a neighbour's key is only the caller's own question, or none (409)."
    ),
    "POST /v1/teach/questions/{key}/dismiss": (
        "`key` is a topic key, as for /answer; it names no row a neighbour owns."
    ),
    "POST /v1/copilot/runs/{run_id}/stop": (
        "a run id names an answer in flight, not a row; the route answers 202 with the same "
        "body to every caller and stops only a run whose recorded owner is the caller "
        "(`copilot/run_control.request_stop`), so a neighbour's id does nothing and reveals "
        "nothing. `copilot/run_control_test` pins that."
    ),
}


async def test_every_id_route_in_the_client_space_is_swept() -> None:
    """The half the sweep did not have, and the reason it missed one for two audits.

    `_IDOR_ROUTES` is a hand-written list checked for one direction only — every entry
    names a live route. Nothing asked the other direction: is every live route in the
    list? So a `{id}` route added afterwards was not swept, and nothing anywhere went
    red. `GET /v1/integrations/deliveries/{delivery_id}/payload` was exactly that route
    — the unredacted CRM body, on the one table in this module with no RLS policy — and
    it was found by walking the route table, not by reading the list.

    Derived from the live app, so the list can only fall behind the routes for as long as
    it takes CI to run. Admin and ops paths are out of scope here for the reason
    `route_shape_test` gives: nothing in `/v1/admin` or `/v1/ops` is reachable with a
    client credential at all, and `admin_security_test` owns that boundary.
    """
    from apps.api.core.rbac import PUBLIC_PREFIXES, iter_api_routes

    swept = {(method, path) for method, path, _b, _h in _IDOR_ROUTES}
    unswept = []
    for route in iter_api_routes(app):
        if any(route.path.startswith(prefix) for prefix in PUBLIC_PREFIXES):
            continue
        if route.path.startswith(("/v1/admin", "/v1/ops")):
            continue
        if "{" not in route.path:
            continue
        for method in sorted(route.methods or []):
            if (method, route.path) in swept:
                continue
            if f"{method} {route.path}" in _NOT_AN_OBJECT_REFERENCE:
                continue
            unswept.append(f"{method} {route.path}")

    assert not unswept, (
        "these client-realm routes take a caller-supplied id that the IDOR sweep never "
        f"drives with a neighbour's real value: {unswept}. Add them to _IDOR_ROUTES with "
        "a seeded row, or record in _NOT_AN_OBJECT_REFERENCE why the id names nothing a "
        "neighbour owns."
    )
    # The registry may only ever shrink: an exemption whose route is gone is a standing
    # permission waiting for the path to be reused (`check_public_routes` clause 2).
    live = {
        f"{method} {route.path}" for route in iter_api_routes(app) for method in route.methods or []
    }
    stale = sorted(set(_NOT_AN_OBJECT_REFERENCE) - live)
    assert not stale, f"_NOT_AN_OBJECT_REFERENCE names routes that no longer exist: {stale}"


#: (method, template, body, headers, what the 404 must name). The PATH addresses the
#: caller's OWN row and the BODY names the neighbour's, so a refusal can only come from the
#: body reference. The path sweep above cannot see this shape: there the path is the
#: neighbour's too, and the path's 404 hides whatever the handler does with the body.
#: PostgreSQL validates foreign keys with row security bypassed, so a handler that writes a
#: body id without first reading it under the caller's RLS (`db/ownership.assert_visible`)
#: stores a cross-tenant reference and answers 2xx (OWASP API1:2023, BOLA).
_BODY_REFERENCE_ROUTES: tuple[tuple[str, str, dict[str, object], dict[str, str], str], ...] = (
    (
        "POST",
        "/v1/lead-fields/replace",
        {"jobs": [{"kind": "line", "id": "{line_id}", "digest": "x"}]},
        {},
        "Inbound line",
    ),
    (
        "POST",
        "/v1/one-calls",
        {"phone": "+919000012345", "agent_id": "{agent_id}", "reason": "Hi"},
        {"Idempotency-Key": "idor-body-one-call"},
        "Agent",
    ),
    (
        "POST",
        "/v1/leads/{lead_id}/callbacks",
        {"at": _TOMORROW_NOON_IST, "agent_id": "{agent_id}"},
        {"Idempotency-Key": "idor-body-callback"},
        "Agent",
    ),
    (
        "POST",
        "/v1/whatsapp/templates",
        {
            "account_id": "{account_id}",
            "name": "idor_body",
            "language": "en",
            "category": "UTILITY",
            "body": "Hello",
        },
        {},
        "WhatsApp account",
    ),
    ("PATCH", "/v1/campaigns/{campaign_id}", {"agent_id": "{agent_id}"}, {}, "Agent"),
    ("PATCH", "/v1/campaigns/{campaign_id}", {"number_id": "{number_id}"}, {}, "Phone number"),
    ("PUT", "/v1/campaigns/{campaign_id}/sources", {"source_ids": ["{source_id}"]}, {}, "Source"),
    ("POST", "/v1/inbound-lines", {"agent_id": "{agent_id}", "name": "Taken"}, {}, "Agent"),
    ("PUT", "/v1/inbound-lines/{line_id}/sources", {"source_ids": ["{source_id}"]}, {}, "Source"),
    (
        "PUT",
        "/v1/agents/{agent_id}/handoff",
        {"enabled": True, "members": [{"contact_id": "{contact_id}"}]},
        {},
        "Contact",
    ),
    (
        "POST",
        "/v1/agents/{agent_id}/actions",
        {
            "kind": "custom_api",
            "name": "body_ref_tool",
            "description": "Body reference",
            "credential_id": "{credential_id}",
            "config": {"url": "https://example.com/x", "method": "POST"},
        },
        {},
        "Credential",
    ),
)


def _fill(value: object, ids: dict[str, str]) -> object:
    if isinstance(value, str):
        return ids.get(value.strip("{}"), value) if value.startswith("{") else value
    if isinstance(value, list):
        return [_fill(item, ids) for item in value]
    if isinstance(value, dict):
        return {key: _fill(item, ids) for key, item in value.items()}
    return value


async def test_a_neighbours_id_in_the_body_of_ones_own_request_is_not_found() -> None:
    """Tenant B, on B's own agent, lead or lead source, names tenant A's real row in the
    body. Every such request is 404 naming the BODY's kind of row, so the refusal is the
    reference and not the path."""
    org_a, org_b = await _make_org(), await _make_org()
    tenant_a, tenant_b = uuid.UUID(str(org_a["id"])), uuid.UUID(str(org_b["id"]))
    user_a, _token_a = await _make_member(tenant_a)
    user_b, token_b = await _make_member(tenant_b)
    theirs = await _seed_one_of_everything(tenant_a, user_a)
    own = await _seed_one_of_everything(tenant_b, user_b)

    headers = {"Authorization": f"Bearer {token_b}", "X-Org-Slug": str(org_b["slug"])}
    offenders: list[str] = []
    async with _client() as http:
        for method, template, body, extra, noun in _BODY_REFERENCE_ROUTES:
            path = template
            for key, value in own.items():
                path = path.replace("{" + key + "}", value)
            assert "{" not in path, f"{template}: no own id for this parameter"
            sent = {k: _fill(v, theirs) for k, v in body.items()}
            response = await http.request(method, path, headers={**headers, **extra}, json=sent)
            payload = response.json() if response.content else {}
            title = payload.get("title") if isinstance(payload, dict) else None
            if response.status_code != 404 or title != f"{noun} not found":
                offenders.append(f"{method} {template} -> {response.status_code} {title!r}")

    assert not offenders, (
        "a request on the caller's own row that names a neighbour's row in its body was not "
        f"refused as that row being absent: {offenders}"
    )


# --- 2. one credential, one bucket ---------------------------------------------------


@pytest.fixture
def tight_client_api(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """`client_api` turned down to a number a test can reach, on an hour-long window so
    no wall-clock boundary can fall mid-test (the reason `rate_limit_behaviour_test`
    widens rather than narrows). The profile NAME is unchanged, so this exercises the
    real Redis key layout."""
    monkeypatch.setitem(
        ratelimit.PROFILES,
        "client_api",
        LimitProfile("client_api", per_client=3, per_tenant=900, window_s=3600),
    )
    yield


def test_one_session_is_one_credential_however_the_header_is_typed() -> None:
    """The parser, at the unit. Five spellings, one token."""
    token = "dev:client:user_abc"
    spellings = (
        f"Bearer {token}",
        f"bearer {token}",
        f"BEARER {token}",
        f"Bearer  {token}",
        f"Bearer {token}   ",
    )
    assert {bearer_token(value) for value in spellings} == {token}
    # And what is NOT a bearer credential says so, rather than becoming one.
    assert bearer_token(None) is None
    assert bearer_token("") is None
    assert bearer_token("Bearer") is None
    assert bearer_token("Bearer    ") is None
    assert bearer_token("Basic dXNlcjpwYXNz") is None
    assert bearer_token("Bearer dev:client:a\x00b") is None


async def test_one_credential_cannot_multiply_its_own_rate_limit_budget(
    tight_client_api: None,
) -> None:
    """THE DEFECT, over HTTP: spend the budget, then keep going by respelling the header.

    Each respelling authenticates identically — the control is that the first four
    requests came back 200 and the fifth 429, so the session is real and the limit is
    real — and each used to land in its own Redis bucket, because the key was a hash of
    the raw header rather than of the credential. Padding with spaces makes that
    unbounded, which is why the last spelling is the padded one.
    """
    org = await _make_org()
    _user_id, token = await _make_member(uuid.UUID(str(org["id"])))
    slug = {"X-Org-Slug": str(org["slug"])}

    async with _client() as http:
        spent = [
            (await http.get("/v1/agents", headers={"Authorization": f"Bearer {token}", **slug}))
            for _ in range(4)
        ]
        codes = [r.status_code for r in spent]
        assert codes == [200, 200, 200, 429], (
            f"the control: this session works and this limit bites — {codes}"
        )
        respellings = [
            f"bearer {token}",
            f"BEARER {token}",
            f"Bearer  {token}",
            f"Bearer {token} ",
        ]
        after = [
            (await http.get("/v1/agents", headers={"Authorization": value, **slug})).status_code
            for value in respellings
        ]

    assert after == [429, 429, 429, 429], (
        f"one session bought {after.count(200)} extra budgets by retyping its own header"
    )


# --- 3. the JWKS fetch that no longer exists ------------------------------------------
#
# TWO TESTS STOOD HERE AND ARE GONE WITH THEIR SUBJECT (D-177). They were the sharpest
# findings of this pass and they are worth recording rather than deleting silently, because
# what closed them was not a fix:
#
#   (a) `PyJWKClient.get_signing_key` fetched over `urllib`, SYNCHRONOUSLY, from an `async
#       def`. `get_signing_key` refetches the whole key set whenever the `kid` is not in it
#       and a failed lookup is never memoised, so ANY anonymous caller could force one
#       blocking fetch per request by varying the `kid` of an unsigned JWT — one second of
#       vendor latency was one second in which this process served nobody, `/healthz`
#       included. The fix was `asyncio.to_thread`; the test measured "did the loop keep
#       running" rather than elapsed time.
#   (b) Off the loop is not free, it is a worker thread, and PyJWT's default timeout is 30
#       seconds — 30 seconds of a thread per hostile request. `JWKS_FETCH_TIMEOUT_S = 5`
#       bounded it.
#
# Neither is expressible now: authentication performs NO NETWORK IO of any kind. A session
# is a row, `verify_session` is one indexed SELECT on a 32-byte fingerprint, and there is no
# third party whose latency a stranger can aim at this process. That is the largest
# operational property D-177 bought and it is worth naming here, where the defect lived,
# rather than only in the decision log.
#
# What survives in this file is the shape of the finding rather than its subject: an
# UNAUTHENTICATED caller must not be able to make this process do unbounded work. Sections
# 1, 2 and 4 are that same question asked of the rate limiter's bucket key, the header
# spelling and the body cap.


# --- 4. the body cap counts what it cannot be told ----------------------------------


async def test_an_oversized_body_is_refused_whether_or_not_it_declares_its_length() -> None:
    """`Content-Length` is optional on the wire; the cap must not be.

    Both halves are driven in one test so the assertion is a DIFFERENCE rather than a
    status code: the declared request is the control, and it was already refused. The
    chunked one is the same bytes with one header changed, and it used to be buffered
    whole by `await request.json()` — nginx's `client_max_body_size` on the api vhost is
    25m (`infra/nginx/calevate.conf.template`), so the edge was not the backstop that
    argument assumed.

    `/v1/auth/signup` is the target because it is unauthenticated: the caller who can do
    this needs no account, which is what makes the memory the interesting part.
    """
    payload = b"x" * (5 * 1024 * 1024)
    assert len(payload) > 2 * 1024 * 1024, "the body must actually exceed MAX_BODY_BYTES"

    async def chunks() -> AsyncIterator[bytes]:
        for start in range(0, len(payload), 65536):
            yield payload[start : start + 65536]

    async with _client() as http:
        declared = await http.post(
            "/v1/auth/signup", content=payload, headers={"Content-Type": "application/json"}
        )
        chunked = await http.post(
            "/v1/auth/signup", content=chunks(), headers={"Content-Type": "application/json"}
        )
        # The control on the OTHER side: an ordinary small body still reaches the handler.
        small = await http.post("/v1/auth/signup", json={})

    assert declared.status_code == 413, declared.text
    assert chunked.status_code == 413, (
        f"a chunked body of {len(payload)} bytes was accepted: {chunked.status_code}"
    )
    for name, response in (("declared", declared), ("chunked", chunked)):
        assert response.json()["type"].endswith("/payload_too_large"), f"{name}: {response.text}"
    assert small.status_code not in (413, 500), (
        f"the cap now refuses ordinary requests too: {small.status_code} {small.text}"
    )
