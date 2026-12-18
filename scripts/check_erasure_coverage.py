"""Guardrail: every table holding a data principal's data is reached by an erasure arm.

**WHY THIS EXISTS AT ALL.** Every comparable obligation in this repository is structurally
enumerated — tenant isolation by `check_rls_coverage` (against `pg_class`/`pg_policy`,
both directions), append-only ledgers by `check_ledger_immutability`, operator alarms by
`check_alarm_wiring`, response length by `check_list_bounds`. The DPDP §12 erasure — the
legally most expensive of them, because its output is a CERTIFICATE we hand to a data
principal — was enforced by reading. Twice that failed, months apart, and the code records
both: `handoff_attempts` ("nothing else named this table: not `execute_deletion_request`,
not `deletion_proof`, not the tenant-erasure register, and not one `retention_policies`
category, so the row survived BOTH clocks") and `outbox_messages` ("every tenant-scoped arm
of both erasures was structurally blind to it"). Each was found by a person, late.

The failure it permits is silent and expensive: a new table lands holding a caller's words
or number, ships WITH its RLS policy and its list bound because those gates exist, is
reached by no erasure arm — and a §12 certificate is then issued that is FALSE while
nothing turns red.

**THE RULE.** Every live table carrying a SUBJECT-LINKED column either appears in the SQL
of an erasure arm, or is listed in `ERASURE_EXEMPT` with a reason a reviewer can weigh.
Both directions, on `check_rls_coverage`'s terms: a table with no arm fails, and an
exemption naming a table that no longer exists fails too.

**AND THE RULE IS ASKED ONCE PER ENTRYPOINT, WHICH IS THE CORRECTION OF 18 SEP 2026.**
This file used to union the two erasures — `execute_deletion_request` (one data principal,
DPDP §12) and `execute_tenant_erasure` (a whole account offboarding) — into ONE `tables`
set and then ask "is this table in that set". Those are different obligations with
different certificates, and a union answers the easier one: a table reached ONLY by the
tenant erasure satisfied the guard for the per-subject one, so the per-subject certificate
could enumerate an erasure that never happened while this file printed OK. That is not
hypothetical — `copilot_memories` passed that way, and the per-subject erasure has no arm
over it at all (the tenant path deletes every row; the subject path is keyed on a phone
number and `copilot/memory.redacted_content` has already replaced the numbers, so it has
no predicate to use). The guard could not see the difference because it had thrown the
difference away before it asked.

So reach is computed PER ENTRYPOINT and the question is asked per entrypoint, and a table
reached by only one of them is an ENTRY IN `ENTRYPOINT_EXEMPT` — a registered argument
about a specific certificate — rather than an accident of set union. That turns "the
tenant erasure covers it" from a silent pass into a sentence somebody wrote and a
reviewer can disagree with.

**THE THREE SHAPES**, taken from `check_rls_coverage`'s rule 7 rather than invented beside
it — that file already had to answer "which tables hold a person's data" and its answers
are imported here where they are the same question:

1. **A SUBJECT HANDLE.** A column naming the data principal directly: any `*e164*` column,
   `phone`, or one of our one-way `*subject_ref*` handles. This is what the erasure is
   KEYED on, so a table carrying one is a table the erasure was supposed to find.
2. **A LINK TO A CALL OR A LEAD.** A foreign key to `calls` or `leads` — the two rows the
   subject erasure enumerates first. A child of either is that person's data at one remove,
   and the `ON DELETE CASCADE` never fires because a DPDP erasure EMPTIES a call rather
   than deleting it (`_erase_handoff_briefs` had to be written to say exactly this).
3. **A FREE-TEXT OR JSONB PAYLOAD.** The caller's own words, or a body holding them.
   `_INLINE_PAYLOAD_COLUMNS` is imported from `check_rls_coverage` verbatim — the same two
   jsonb columns it added rule 7c for — and widened here with the text columns this repo
   actually stores prose in, because `handoff_attempts.reason` and
   `knowledge_gap_occurrences.question_redacted` are the exact shape that got missed.

Column names are ENUMERATED rather than pattern-matched, for `check_rls_coverage`'s own
reason: the property that matters is "this column holds a person's data", which is a
judgement about a column and not a spelling. `name` is deliberately NOT in the list — it is
the label of an agent, a campaign or a saved view far more often than it is a caller's, and
a rule producing twenty entries nobody would ever ask about is a register nobody reads,
which is the failure mode the register exists to avoid.

**WHAT COUNTS AS COVERED, AND WHY IT IS A CALL GRAPH RATHER THAN A GREP.** `retention.py`
holds BOTH clocks — the retention sweep and the erasure — and a table swept by retention
but unreachable by erasure is precisely the defect `handoff_attempts` was ("survived BOTH
clocks" is one sentence about two different failures). So coverage is computed from the SQL
reachable FROM THE ERASURE ENTRYPOINTS: each entrypoint's body, the module-level SQL
constants it names, and the helpers it calls, followed across the erasure modules. A table
named only in a comment or only in a sweep arm is NOT covered, which is the whole point.

**AND A BLIND-SPOT ARM (`check_wiring`'s rule 5, `check_metadata_columns`' exit 2).** Three
of the questions here compare a live schema against a set extracted from source, and a
comparison whose right side is empty answers "covered" for nothing and "exempt" for
everything — or, worse, a moved file makes the scan see no SQL at all and every table
fails, which reads as noise and gets exempted away. So the extraction is checked against
anchors it must always find before any verdict is reached, and a scan that cannot see its
own subject exits 2 REFUSED rather than printing a verdict.

Run: uv run python -m scripts.check_erasure_coverage   (needs a migrated DB; owner URL)
"""

from __future__ import annotations

import ast
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import Connection, Engine, create_engine, text

from scripts.check_rls_coverage import _INLINE_PAYLOAD_COLUMNS

REPO_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(REPO_ROOT / ".env")

#: An exemption is an argument, not a checkbox — `check_rls_coverage`'s constant and its
#: reasoning, kept at the same number so the two registers cannot drift into different
#: standards of proof.
MIN_EXEMPTION_REASON = 40

# ── shape 1: a column naming the data principal ────────────────────────────────────────
#: Enumerated for `check_rls_coverage`'s reason. `email` is deliberately absent: every
#: email column in this schema (`users`, `admin_users`, `invitations`) belongs to the
#: CLIENT'S OWN STAFF or to ours — a different data principal on a different lawful basis,
#: whose data ends with the ENGAGEMENT and not with one caller's §12 request. That is the
#: same distinction `_erase_handoff_briefs` makes about `destination_e164`.
#: `test_numbers` (`organizations`) is a list of E.164 numbers a test call rang, which can be
#: anybody's phone.
_SUBJECT_HANDLE_COLUMNS = (
    "phone",
    "subject_ref",
    "erased_subject_ref",
    "caller_ref",
    "test_numbers",
)

_SUBJECT_HANDLE_SQL = text(
    "SELECT DISTINCT c.relname FROM pg_class c "
    "JOIN pg_namespace n ON n.oid = c.relnamespace "
    "JOIN pg_attribute a ON a.attrelid = c.oid "
    "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') "
    "AND (a.attname LIKE '%%e164%%' OR a.attname = ANY(:cols)) "
    "AND a.attnum > 0 AND NOT a.attisdropped"
)

# ── shape 2: a foreign key into the two rows an erasure enumerates ─────────────────────
_SUBJECT_PARENTS = ("calls", "leads")

_SUBJECT_FK_SQL = text(
    "SELECT DISTINCT c.relname FROM pg_constraint k "
    "JOIN pg_class c ON c.oid = k.conrelid "
    "JOIN pg_class f ON f.oid = k.confrelid "
    "JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE k.contype = 'f' AND n.nspname = 'public' AND f.relname = ANY(:parents)"
)

# ── shape 3: the caller's own words, or a body holding them ────────────────────────────
#: Text columns this repo stores PROSE in. `handoff_attempts.reason`/`summary` and
#: `knowledge_gap_occurrences.question_redacted` are why the list is not shorter: both are
#: a model's or a caller's sentences, both survived redaction intact ("redaction removes
#: IDENTIFIERS from a sentence and leaves the SENTENCE"), and one of them is a table that
#: no erasure arm reached for months.
_FREE_TEXT_COLUMNS = (
    "content",
    "text",
    "text_redacted",
    "summary",
    "question_redacted",
    "note",
    "notes",
    "reason",
    "body",
    "transcript",
)
#: jsonb bodies. `_INLINE_PAYLOAD_COLUMNS` is `check_rls_coverage`'s own pair, imported so
#: a column added there is a column asked about here. `data` and `moments` are this file's
#: addition: `call_extractions.data` is "the caller's name, their callback number and every
#: schema field the model captured", which is the densest personal-data column in the
#: schema and is not a `payload`.
_PAYLOAD_COLUMNS = (*_INLINE_PAYLOAD_COLUMNS, "data", "moments")

_PROSE_TABLE_SQL = text(
    "SELECT DISTINCT c.relname FROM pg_class c "
    "JOIN pg_namespace n ON n.oid = c.relnamespace "
    "JOIN pg_attribute a ON a.attrelid = c.oid "
    "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND a.attnum > 0 "
    "AND NOT a.attisdropped AND ("
    "  (a.attname = ANY(:text_cols) AND a.atttypid IN ('text'::regtype, 'varchar'::regtype))"
    "  OR (a.attname = ANY(:json_cols) AND a.atttypid = 'jsonb'::regtype))"
)

_ALL_TABLE_SQL = text(
    "SELECT c.relname FROM pg_class c "
    "JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')"
)

# ── the erasure surface, as source ─────────────────────────────────────────────────────
#: The modules that hold erasure SQL. Enumerated rather than globbed because the question
#: is "which code is an erasure", and that is a judgement: `workers/retention.py` holds the
#: erasure AND the retention sweep, and only one of them discharges a §12 request.
ERASURE_SOURCES: tuple[Path, ...] = (
    REPO_ROOT / "apps" / "workers" / "retention.py",
    REPO_ROOT / "apps" / "api" / "compliance" / "tenant_erasure.py",
    REPO_ROOT / "apps" / "api" / "compliance" / "deletion.py",
    REPO_ROOT / "apps" / "api" / "retrieval" / "caller_erasure.py",
    # The arm that reaches the copy which is NOT in this database. `purge_tenant_index`
    # empties `kb_index_documents` — the ledger of what the external search index was sent —
    # so the walk below can see that table reached from
    # `execute_tenant_erasure` rather than taking it on trust from a docstring.
    REPO_ROOT / "apps" / "api" / "retrieval" / "supermemory_index.py",
    REPO_ROOT / "apps" / "api" / "insights" / "service.py",
)

#: Where an erasure BEGINS. The walk starts here and follows calls, so the retention
#: sweep's own arms — which live in the same file and reach many of the same tables — are
#: not mistaken for erasure coverage.
ERASURE_ENTRYPOINTS: tuple[str, ...] = (
    "execute_deletion_request",
    "execute_tenant_erasure",
)

#: Tables the walk must find before this file is entitled to a verdict. If it stops seeing
#: these, the scan is broken (a moved file, a renamed entrypoint, a refactor into a class)
#: and every answer it gives is worthless — `check_wiring`'s `blind_spots()` exactly.
COVERAGE_ANCHORS = frozenset(
    {
        "calls",
        "leads",
        "transcript_turns",
        "call_extractions",
        "campaign_contacts",
        "copilot_memories",
        "outbox_messages",
        "handoff_attempts",
    }
)

#: `FROM x`, `UPDATE x`, `DELETE FROM x`, `INTO x`, `JOIN x` — every way a table's name
#: appears in the SQL this repo writes. Deliberately generous: a table MENTIONED anywhere
#: in an erasure statement is one the author had in mind, and the cost of counting a JOIN
#: as coverage is far below the cost of a false gap that trains people to exempt.
_TABLE_IN_SQL = re.compile(
    r"\b(?:FROM|JOIN|UPDATE|INTO)\s+(?:ONLY\s+)?\"?([a-z_][a-z0-9_]*)\"?", re.IGNORECASE
)
#: Words that follow those keywords and are not tables.
_SQL_NOISE = frozenset({"select", "values", "set", "only", "lateral", "where", "as"})


# ── what is deliberately outside an erasure, and why ───────────────────────────────────
#
# `RLS_EXEMPT_TENANT_COLUMNS`' contract, one obligation along: this dict is the ONE place a
# reviewer learns what an erasure does not reach and on what argument. Every entry has to
# survive the question a regulator asks — "you certified this person was erased; what is
# in that table?" — and several of these entries are also published to the data principal
# in `compliance/deletion.ERASURE_LIMITATIONS`, which is where the client-facing wording
# of the same fact lives.
ERASURE_EXEMPT: dict[str, str] = {
    # ── append-only ledgers (hard rule 4) ───────────────────────────────────────────────
    "consent_ledger": (
        "Append-only proof that a call was permitted, carrying the caller's number by "
        "design. Erasing it would destroy the evidence that the contact was lawful rather "
        "than reduce what is known about the person — and hard rule 4 forbids the DELETE "
        "in any case. Published to the data principal: ERASURE_LIMITATIONS 'consent "
        "records', ERASURE_EXCEPTIONS keyword 'consent'."
    ),
    "call_metering_refusals": (
        "Append-only record that ONE leg of ONE call could not be honestly priced, written "
        "instead of a zero that would meter real spend as free (hard rule 7). It carries no "
        "personal data of its own and no column one could be put in: every field is an id, a "
        "machine code, or prose this repository authored. Deleting "
        "a row would erase the evidence that an invoice was short, not anything about the "
        "caller. Same shape and same grounds as `usage_events` beneath it. Published: "
        "ERASURE_LIMITATIONS 'billing records'."
    ),
    "usage_events": (
        "Append-only ledger of minutes and money, linked to a call and carrying no "
        "personal data of its own. Deleting a row would silently rewrite a closed billing "
        "period (hard rules 4 and 7). Published: ERASURE_LIMITATIONS 'billing records'."
    ),
    "whatsapp_alert_optin_ledger": (
        "Append-only record of a CLIENT STAFF member consenting to receive hot-lead "
        "alerts on their own mobile. A different data principal on a different lawful "
        "basis: the number is the client's employee's, not the caller's, and it ends with "
        "the engagement rather than with one caller's §12 request."
    ),
    # ── the client's own people, not the caller ────────────────────────────────────────
    "users": (
        "The client's own staff accounts — their email and their mobile, held to log them "
        "in and to reach them. `_erase_handoff_briefs`' distinction exactly: a different "
        "data principal, whose data the tenant erasure ends (`memberships` in the "
        "tenant-erasure register) and whose own §12 request would be a different request."
    ),
    "agent_handoff_members": (
        "The client's staff rota for warm transfers: a label, a note and the member's own "
        "mobile. `_erase_handoff_briefs` states the position on this exact number — "
        "clearing it would delete the client's record of who takes their calls while "
        "removing nothing of the caller's. Staff numbers end with the ENGAGEMENT."
    ),
    # ── phone numbers that are not a caller's ──────────────────────────────────────────
    "phone_numbers": (
        "The DIDs the client rents and answers on — the number that RANG, not the number "
        "that rang it. It is the business's own telephone number, held to route calls and "
        "to bill the rental, and it survives every caller's erasure by definition."
    ),
    "phone_number_holds": (
        "A stopped client's rented number held until it is released (D-860). `reason` and "
        "`end_reason` are CHECK-constrained codes of ours (`account_closed`, `released`, ...), "
        "never text anybody typed; the rest is ids and instants about the business's own "
        "number, which outlives an erasure like `phone_numbers` does, and an open hold must "
        "outlive a tenant erasure so the number is still released before its renewal."
    ),
    "dnc_list": (
        "Suppression, and erasing it would make the person CALLABLE again — the opposite "
        "of what the entry is for. It records a number and a scope and nothing else about "
        "the person. Published to the data principal: ERASURE_LIMITATIONS 'do-not-call', "
        "ERASURE_EXCEPTIONS keyword 'do-not-call'."
    ),
    # ── the erasure's own machinery ────────────────────────────────────────────────────
    "processor_erasure_tasks": (
        "The obligation this erasure could NOT discharge, recorded rather than implied "
        "(D-433): a vendor id to quote in a written deletion request, and a `subject_ref` "
        "that is already the one-way handle. Erasing it would delete the only record that "
        "a sub-processor still holds a copy — the opposite of the duty."
    ),
    "retention_worklist": (
        "Platform sweep bookkeeping: three columns — a tenant id, the `reason` that tenant "
        "was registered as sweepable (an authored string of ours), and when. No caller's "
        "data of any kind, and it is what makes the other clock run."
    ),
    # ── operator and client prose that is not about a caller ───────────────────────────
    "spoken_style_publications": (
        "Platform-scoped (D-744): the founder's publication of a language's reviewed spoken "
        "style. Its free text is the reviewer's own name for the stamp and their note on the "
        "change; it names no caller and belongs to no tenant."
    ),
    "call_word_revisions": (
        "Platform-scoped (G-C2): the founder's edits to the words the call checks listen for. "
        "Its `note` is the editor's reason for a change to a word list; it names no caller "
        "and belongs to no tenant."
    ),
    "credit_ledger": (
        "Append-only money (hard rules 4 and 7). Its `reason` is an authored code or an "
        "operator's note about a top-up or an adjustment — the client's commercial record, "
        "with no caller named in it."
    ),
    "platform_settings": (
        "Platform configuration, one row for the whole deployment. Its `note` is an "
        "operator's note about a setting; no tenant's data and no caller's."
    ),
    "platform_list_rate_cancellations": (
        "Platform pricing state: which rate card was withdrawn before it took effect, "
        "which operator withdrew it and their stated `reason`. A card is deployment-wide "
        "and prices no one client, so no data principal is named here even indirectly — "
        "and it is append-only (hard rule 4) because a withdrawal that could itself be "
        "un-recorded would spring the cancelled card back into force on every reader at "
        "once. RLS-exempt on the same ground."
    ),
    "platform_mistake_fixes": (
        "An operator's one-line note that a mistake kind of the platform's own speaking "
        "rules is fixed (D-949): a kind, the note, an admin id and a time. Platform state "
        "with no tenant and no call; the note says what rule changed, never who called."
    ),
    "platform_maintenance_windows": (
        "Platform state: a window and the operator's `reason` for it. Deployment-wide, "
        "never about a person, and RLS-exempt for the same reason."
    ),
    "tenant_feature_flags": (
        "Configuration rows: a flag, a tenant and the operator's `reason` for setting it. "
        "The client's account configuration rather than any caller's record."
    ),
    "prompt_versions": (
        "The agent's own SCRIPT — the prompt body and our notes on it, authored by the "
        "client or by us. It is what the agent SAYS, not what any caller said; a caller's "
        "words never reach it."
    ),
    "dlt_templates": (
        "Registered DLT template bodies. Regulator-approved message text with variable "
        "placeholders, authored by the client and registered with the DLT platform — no "
        "caller's data, and the registration is a compliance artefact we cannot alter."
    ),
    "idempotency_records": (
        "Replay protection: a key and a stored `response_payload` so a retried request "
        "returns the same answer. Platform-scoped, already RLS-exempt for that reason, and "
        "scrubbed on its own short reliability clock (`prune_reliability_tables`) rather "
        "than per subject — a subject predicate over a hashed replay key does not exist."
    ),
    "qa_reports": (
        "The stored monthly QA report. Its `data` is a `whyb_shared.QaReport`, "
        "computed by `scripts/qa_report` from the GOLDEN-TRANSCRIPT FIXTURES rather than "
        "from any tenant's calls, and the model is built so there is nothing to mask: "
        "scenario class labels (ours), extraction field labels (the client's own column "
        "names) and counts, asserted against every fixture by "
        "tests/eval_qa_report_test.py. No caller is in it to erase."
    ),
    "lead_events": (
        "The lead TIMELINE, and this entry rests on an audit rather than on a schema "
        "property, which is why it is written out. `crm/service.py`'s payload audit reads "
        "all six producers in three deployables: every one writes our own ids, our own "
        "enum values and authored snake_case codes — never a phone number, transcript text "
        "or an extraction payload — and the read path whitelists KEYS and re-checks VALUES "
        "against `_AUTHORED_CODE` so a seventh producer writing prose degrades to 'no "
        "detail' instead of to a leak. A producer that writes a caller's words to this "
        "column breaks that audit, and this entry with it."
    ),
    "kb_retrieval_logs": (
        "⚠ THE ONE ENTRY HERE THAT IS TRUE ABOUT THE ROWS AND NOT ABOUT THE COLUMN, so "
        "it is written out at length. `kb_retrieval_logs.query` is `NOT NULL` text and its "
        "own model says it would hold RAW CALLER UTTERANCES — a table an erasure would "
        "have to reach the day it holds anything. It holds nothing: nothing writes it and "
        "nothing can yet, because in-call retrieval happens inside the engine (D-33) and "
        "neither surface the engine gives us reports a retrieval outcome (pilot gate 8). "
        "That model note is dated and argued at `apps/api/kb/models.py::KbRetrievalLog`, "
        "and it is ENFORCED rather than believed: "
        "`tests/kb_tiers_test.py::test_the_knowledge_gap_report_has_no_producer_and_cannot"
        "_yet` fails the day ANY file under `apps/` names this table, which is the day a "
        "producer lands and the day this entry must be replaced by an erasure arm on both "
        "paths. That test is why this exemption cannot expire silently, and it is the only "
        "reason an exemption of this shape is acceptable at all."
    ),
    "call_engine_latency": (
        "The engine's own per-turn timings for one call — milliseconds and a component "
        "name, nothing else. Numbers about a conversation are not a record of the person "
        "who had it, and the call row itself is erased."
    ),
    "call_mistakes": (
        "What the agent got wrong on one call (D-949): a mistake kind and a turn index, "
        "nothing else. No words and no number are stored; the kind names the agent's "
        "behaviour, not the caller. The call's own words go with `calls`."
    ),
    "call_variant_assignments": (
        "Which prompt variant a call was assigned, for the experiment arm. A call id and a "
        "variant id; no words, no number, and the call is erased through `calls`."
    ),
    "qa_call_samples": (
        "The SAMPLING decision: which calls a reviewer was asked to score, and the score. "
        "It holds ids and rubric outcomes, not transcript text — and the sampler already "
        "skips an erased tenant. The sampled call's own words go with `calls`."
    ),
    "agent_voice_switches": (
        "The healer moving one agent between two catalogue voices (D-987): voice ids, rungs, "
        "a closed-set `reason` code (`voice_failed`/`silent_call`, CHECKed) and times. No "
        "caller's words or number has a column here, and the rows CASCADE with the agent."
    ),
    "heal_incidents": (
        "Platform machinery (RLS-exempt like `audit_log`). Its `summary` (D-987) is written "
        "only from `heal_actions` details, which are ids, codes and counts our code authored "
        "and pass `redact_mapping`; no caller's words or number is ever put in one."
    ),
}


#: WHAT ONE ERASURE REACHES AND THE OTHER DELIBERATELY DOES NOT.
#:
#: `ERASURE_EXEMPT` above answers "no erasure touches this, and that is correct".
#: This answers a different and, until 18 Sep 2026, unasked question: "the OTHER
#: entrypoint erases this table — why is it right that THIS one does not?" The union that
#: used to stand in for the answer let `copilot_memories` pass the per-subject guard on
#: the strength of the tenant erasure's DELETE, which is an argument about a different
#: certificate handed to a different person.
#:
#: Keyed by entrypoint, and an entry here is read against that entrypoint ONLY. The same
#: both-directions discipline applies: an entry for a table the named entrypoint actually
#: reaches fails, and so does one that duplicates `ERASURE_EXEMPT`.
ENTRYPOINT_EXEMPT: dict[str, dict[str, str]] = {
    "execute_deletion_request": {
        "carrier_complaints": (
            "A complaint the phone company forwarded under TRAI's UCC process: the reference, "
            "the business's number, the complainant's number and where the complaint stands. "
            "It is the record of a regulatory proceeding we must answer within five business "
            "days, and erasing the number would make that answer impossible; the complainant "
            "stays on the do-not-call list for the same reason. It ends with the engagement, "
            "which `execute_tenant_erasure` covers."
        ),
        "call_line_requests": (
            "The BUSINESS asking WHYB Voice for more calls at once: a number, a short note from "
            "the account's owner to us, and our answer. It is about the account's capacity, "
            "never about a caller, so a caller's deletion request has nothing to match here. "
            "The rows end with the engagement, which `execute_tenant_erasure` covers."
        ),
        "agent_rule_proposals": (
            "A rule the owner taught for one agent's script (how the agent should behave), "
            "the business's own instruction and never a caller's words; a caller's deletion "
            "request has nothing to match here. It ends with the engagement, which "
            "`execute_tenant_erasure` covers."
        ),
        "script_versions": (
            "Earlier versions of a campaign's or inbound line's call script and who wrote "
            "each (D-1039): the business's own script, never a caller's words or number; a "
            "caller's deletion request has nothing to match here. It ends with the "
            "engagement, which `execute_tenant_erasure` covers."
        ),
        "number_applications": (
            "The BUSINESS's own verification at the phone company its number is rented from "
            "(D-1117), and that company's reason when it turned the paperwork down; never a "
            "caller's words or number. It ends with the engagement, which "
            "`execute_tenant_erasure` covers."
        ),
        "weekly_summaries": (
            "Pip's paragraph about the account's week, written from counts and the account's "
            "own campaign names, never from a transcript or a caller's number; a caller's "
            "deletion request has nothing to match here. It ends with the engagement, which "
            "`execute_tenant_erasure` covers."
        ),
        "agent_voice_notes": (
            "How the owner taught one agent to sound on every call (pace, warmth, words to "
            "avoid): the business's own instruction, never a caller's words or number; a "
            "caller's deletion request has nothing to match here. It ends with the "
            "engagement, which `execute_tenant_erasure` covers."
        ),
        "kb_facts": (
            "A fact the BUSINESS wrote about itself in the teach box or on the Knowledge "
            "screen (prices, hours, delivery areas), never a caller's words; a caller's "
            "deletion request has nothing to match here. It ends with the engagement, which "
            "`execute_tenant_erasure` covers."
        ),
        "campaign_materials": (
            "What the BUSINESS gave one campaign to work from (D-992): a note, a link or an "
            "uploaded document, and the owner's own answers to questions its calls raised. "
            "It has no number, no call or lead link and no caller's words — the owner wrote "
            "every field — so a caller's deletion request has nothing to match here. The "
            "rows end with the engagement, which `execute_tenant_erasure` covers."
        ),
        "agent_engine_retirements": (
            "What the adoption job (D-1019) did with an agent's own engine agent: ids, the "
            "vendor handle, an outcome from a CHECK and OUR reason code in `reason`. No caller "
            "is named in any field, so a deletion request has nothing to match here. It ends "
            "with the engagement, which `execute_tenant_erasure` covers."
        ),
        "company_training_materials": (
            "What the BUSINESS gave the company training to be written from: a note, a link "
            "or an uploaded document. The owner wrote every field, so a caller's deletion "
            "request has nothing to match here. It ends with the engagement, which "
            "`execute_tenant_erasure` covers."
        ),
        "forwarded_lines": (
            "The business's OWN published phone number, forwarded to its WHYB Voice number "
            "(D-746), recorded by the account owner who confirmed it belongs to the "
            "business: never a caller's. A caller's deletion request has nothing to match "
            "here; the row ends with the engagement, which `execute_tenant_erasure` covers."
        ),
        "whatsapp_templates": (
            "The BUSINESS's own WhatsApp message templates (D-784): wording the owner or "
            "WHYB Voice wrote with numbered blanks, submitted to the owner's own WhatsApp "
            "account. No caller's words or number is ever stored in one (the blanks are "
            "filled at send time and not kept), so a caller's deletion request has nothing to "
            "match. The rows end with the engagement, which `execute_tenant_erasure` covers."
        ),
        "heal_fallback_phones": (
            "The phone the client's own team answers while the healer holds their agent "
            "(D-701), set by the account owner: a member of the client's staff, not a "
            "caller. A caller's deletion request has nothing to erase here; the number "
            "ends with the engagement, which `execute_tenant_erasure` covers."
        ),
        "business_contacts": (
            "The client's escalation roster (D-695): the staff members an agent may hand a "
            "call to, by name and mobile. A member of the client's staff, not a caller, so a "
            "caller's deletion request has nothing to erase here; the number ends with the "
            "engagement, which `execute_tenant_erasure` covers."
        ),
        "data_rights_requests": (
            "The client's rights desk (D-943): that a person asked to see, correct or erase "
            "their data, when, by which channel and how it was answered — keyed by the same "
            "`subject_ref` the erasure register keeps after completion, and never a number. "
            "It is the record that the erasure request was made and answered, which the "
            "erasure must not destroy any more than it destroys `deletion_requests`; it ends "
            "with the engagement, which `execute_tenant_erasure` covers."
        ),
        "admin_copilot_conversation_turns": (
            "What a WHYB Voice operator asked the console's assistant and its answers, numbers "
            "redacted on write, so there is no number here for this request to match. It is "
            "deleted when the operator's last session ends, within eight hours. The tenant "
            "erasure deletes every turn had while looking at that account."
        ),
        "admin_copilot_memories": (
            "The console assistant's notes of what an operator asked, numbers redacted on "
            "write, so there is no number here to match: the published 'by name' limitation. "
            "`workers/copilot_quality` deletes them after 180 days, and the tenant erasure "
            "deletes every one made while looking at that account."
        ),
        "admin_copilot_actions": (
            "What the console's assistant changed for an operator (D-694): platform switches "
            "and an account's own settings, never a caller's record. `workers/copilot_quality` "
            "deletes them after 180 days, and the tenant erasure empties every one made while "
            "looking at that account."
        ),
        "copilot_plan_targets": (
            "One target of a Pip plan (D-893): a lead id, its order, and OUR OWN sentence for "
            "why it was left out or skipped (a do-not-call match, 'already hot', the calling "
            "rules' refusal) — never a caller's words or number; a lead's name is read "
            "through the lead at display time and never copied here. A caller's deletion "
            "request empties their lead, which the plan card then shows without a name. "
            "The tenant erasure deletes every row."
        ),
        "copilot_notes": (
            "A note Pip left on its own (D-936): a kind, a subject (`account`, a knowledge-gap "
            "id or an ISO week) and a payload of ids and counts — a lead's ID, never its name, "
            "number or words (`copilot/notes.py` composes the line at read time from the rows "
            "the ids point at). A caller's deletion request empties their lead, so a note can "
            "no longer say anything about them; nothing of a data principal is held here to "
            "match. The tenant erasure deletes every row."
        ),
        "copilot_routine_runs": (
            "When one of the in-app assistant's routines ran (D-694): a routine id, the "
            "slot, a status, a task id, and for a skipped run OUR OWN sentence for why "
            "(the author left, two tasks were running, the tick was late) — never a "
            "caller's value, so there is nothing of a data principal in it to match. The "
            "routine's instruction lives in `copilot_routines`, redacted on write by "
            "`copilot/memory.redacted_content`, `copilot_memories`' situation under the same "
            "published 'assistant' limitation. The tenant erasure deletes both tables."
        ),
        "tenant_erasure_requests": (
            "The OFFBOARDING request row and its proof — one row per account closure, "
            "carrying counts, timestamps and the certificate text. It is in scope here "
            "only because `proof` is jsonb, and `deletion_proof` builds it from numbers "
            "and our own authored sentences: no caller's number, words or extracted "
            "fields reach it. A per-subject §12 request has no relation to it at all, and "
            "an arm that deleted or blanked it would destroy an account's own erasure "
            "certificate in response to one caller's request. The tenant erasure writes "
            "it, which is why it is registered here rather than in ERASURE_EXEMPT."
        ),
    },
    "execute_tenant_erasure": {
        "kb_documents": (
            "The client's own knowledge content — the price lists, FAQs and staff details "
            "they uploaded for their agents to quote. The per-subject erasure SEARCHES it "
            "for the number and reports a count without changing it "
            "(`deletion.KB_OUTCOME = 'searched_not_erased'`); the tenant erasure does not "
            "even search, because ending an engagement gives it no subject to search FOR. "
            "Both positions are published: `tenant_erasure.TENANT_ERASURE_EXCEPTIONS` "
            "keyword 'knowledge base' says the content is 'not searched and not changed' "
            "and names the three copies, and what DOES reach part of it is the account's "
            "own `kb` retention policy, which deletes superseded and rejected versions on "
            "its own clock (D-179). Erasing a live knowledge document here would also be "
            "the wrong act: it is the client's own authored content, not a caller's "
            "record."
        ),
    },
}


@dataclass(frozen=True)
class SchemaState:
    """Everything the evaluation needs, so the evaluation is pure and testable."""

    subject_handle_tables: frozenset[str] = frozenset()
    subject_linked_tables: frozenset[str] = frozenset()
    prose_tables: frozenset[str] = frozenset()
    all_tables: frozenset[str] = frozenset()

    @property
    def in_scope(self) -> frozenset[str]:
        return self.subject_handle_tables | self.subject_linked_tables | self.prose_tables

    def shapes_of(self, table: str) -> str:
        shapes = [
            label
            for label, tables in (
                ("subject handle", self.subject_handle_tables),
                ("link to a call/lead", self.subject_linked_tables),
                ("free-text or jsonb payload", self.prose_tables),
            )
            if table in tables
        ]
        return ", ".join(shapes)


@dataclass
class ErasureReach:
    """The tables the erasure entrypoints can actually reach, and how it was worked out.

    `by_entrypoint` is the load-bearing field and `tables` is derived from it. The union
    still exists because the ANCHORS are a question about the scan rather than about any
    one certificate — "can this file still see erasure SQL at all" — and because an
    exemption that names a table SOME arm erases is wrong whichever arm that is.
    """

    by_entrypoint: dict[str, frozenset[str]] = field(default_factory=dict)
    visited: frozenset[str] = frozenset()
    statements: int = 0
    blind_spots: list[str] = field(default_factory=list)

    @property
    def tables(self) -> frozenset[str]:
        if not self.by_entrypoint:
            return frozenset()
        return frozenset().union(*self.by_entrypoint.values())


def fetch_state(engine: Engine) -> SchemaState:
    with engine.connect() as conn:
        return read_state(conn)


def read_state(conn: Connection) -> SchemaState:
    """The four catalog reads, on a caller's connection.

    Split out from `fetch_state` so a test can create a doctored table inside a
    transaction, ask this the question, and roll back — proving the LIVE arm sees a new
    un-erased table without leaving one in a database four other lanes are using.
    """
    handles = {
        r[0] for r in conn.execute(_SUBJECT_HANDLE_SQL, {"cols": list(_SUBJECT_HANDLE_COLUMNS)})
    }
    linked = {r[0] for r in conn.execute(_SUBJECT_FK_SQL, {"parents": list(_SUBJECT_PARENTS)})}
    prose = {
        r[0]
        for r in conn.execute(
            _PROSE_TABLE_SQL,
            {"text_cols": list(_FREE_TEXT_COLUMNS), "json_cols": list(_PAYLOAD_COLUMNS)},
        )
    }
    every = {r[0] for r in conn.execute(_ALL_TABLE_SQL)}
    return SchemaState(
        subject_handle_tables=frozenset(handles),
        subject_linked_tables=frozenset(linked),
        prose_tables=frozenset(prose),
        all_tables=frozenset(every),
    )


def _literal_of(node: ast.AST) -> str | None:
    """The literal text of a string node, f-strings included.

    F-STRINGS ARE NOT OPTIONAL HERE. Half the SQL in this tree is built with one —
    `_TRANSCRIPT_DELETE_SQL` interpolates the shared `_CLOCK` expression,
    `_SCRUB_CHUNKS_SQL` interpolates the forgotten-marker constant — and an f-string
    is an `ast.JoinedStr`, not an `ast.Constant`. Reading only constants silently missed
    `caller_chunks`, a table the erasure demonstrably DOES scrub: the guard's first run
    reported it as an uncovered gap. Interpolations become a SPACE rather than being
    elided, so `FROM {table}` cannot fuse into a table name that never existed.
    """
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.JoinedStr):
        return " ".join(
            part.value
            for part in node.values
            if isinstance(part, ast.Constant) and isinstance(part.value, str)
        )
    return None


def _tables_in(sql: str) -> set[str]:
    return {
        match.group(1).lower()
        for match in _TABLE_IN_SQL.finditer(sql)
        if match.group(1).lower() not in _SQL_NOISE
    }


def _module_strings_and_functions(
    path: Path,
) -> tuple[dict[str, str], dict[str, ast.FunctionDef | ast.AsyncFunctionDef]]:
    """Module-level string constants, and every function defined in the module.

    Docstrings are excluded from the string harvest by construction: only ASSIGNMENTS are
    read, and a docstring is an expression statement. That matters more than it looks —
    `retention.py`'s prose names half the schema, and a scan that read it would report
    coverage the code does not have, which is the one failure mode a guard must not have.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    constants: dict[str, str] = {}
    functions: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            literal = _literal_of(node.value)
            if literal is not None:
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        constants[target.id] = literal
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            literal = _literal_of(node.value)
            if literal is not None and isinstance(node.target, ast.Name):
                constants[node.target.id] = literal
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            functions[node.name] = node
    return constants, functions


def _executable_nodes(function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.AST]:
    """Every node of a function EXCEPT its own docstring.

    The exclusion is the load-bearing half. `retention.py`'s prose names half the schema
    and quotes SQL while explaining it — `_erase_handoff_briefs`' docstring alone talks
    about `agent_handoff_members` — so a scan that read docstrings would report coverage
    the code does not have. A guard that manufactures its own green is worse than none.
    """
    body = function.body
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        body = body[1:]
    return [node for statement in body for node in ast.walk(statement)]


def erasure_reach(sources: tuple[Path, ...] = ERASURE_SOURCES) -> ErasureReach:
    """Every table named in SQL reachable from an erasure entrypoint.

    A bounded call graph rather than a grep, for the reason in the module docstring: this
    file's subject lives beside the RETENTION SWEEP, whose arms reach many of the same
    tables on a completely different clock, and counting those as erasure coverage would
    have re-passed `handoff_attempts` — the table whose comment says it "survived BOTH
    clocks". Resolution is by plain function NAME across the scanned modules, which is
    enough here (these five files define no duplicate names) and is checked by the anchors:
    a resolution that silently stopped working stops finding them.
    """
    blind: list[str] = []
    constants: dict[str, str] = {}
    functions: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
    for path in sources:
        if not path.exists():
            blind.append(f"erasure source {path.relative_to(REPO_ROOT)} does not exist")
            continue
        module_constants, module_functions = _module_strings_and_functions(path)
        constants.update(module_constants)
        functions.update(module_functions)

    by_entrypoint: dict[str, frozenset[str]] = {}
    visited: set[str] = set()
    statements = 0
    for name in ERASURE_ENTRYPOINTS:
        if name not in functions:
            blind.append(f"erasure entrypoint `{name}` is defined in none of the scanned sources")
            continue
        # ONE WALK PER ENTRYPOINT, each from a fresh `seen` set. Sharing one `visited`
        # across both would make the second walk skip every helper the first had already
        # entered — the union bug again, one layer down and harder to see.
        tables, seen, found = _walk_from(name, functions, constants)
        by_entrypoint[name] = frozenset(tables)
        visited |= seen
        statements += found
        if not tables:
            blind.append(
                f"erasure entrypoint `{name}` reaches no table at all — the walk can no "
                "longer see its SQL, so every verdict about it would be about the scan"
            )
    return ErasureReach(
        by_entrypoint=by_entrypoint,
        visited=frozenset(visited),
        statements=statements,
        blind_spots=blind,
    )


def _walk_from(
    entrypoint: str,
    functions: dict[str, ast.FunctionDef | ast.AsyncFunctionDef],
    constants: dict[str, str],
) -> tuple[set[str], set[str], int]:
    """(tables, functions visited, statements) reachable from ONE entrypoint."""
    tables: set[str] = set()
    visited: set[str] = set()
    statements = 0
    queue = [entrypoint]
    while queue:
        name = queue.pop()
        if name in visited or name not in functions:
            continue
        visited.add(name)
        for node in _executable_nodes(functions[name]):
            literal = _literal_of(node)
            if literal is not None:
                found = _tables_in(literal)
                if found:
                    statements += 1
                tables |= found
            elif isinstance(node, ast.Name) and node.id in constants:
                found = _tables_in(constants[node.id])
                if found:
                    statements += 1
                tables |= found
            elif isinstance(node, ast.Call):
                target = node.func
                callee = (
                    target.id
                    if isinstance(target, ast.Name)
                    else target.attr
                    if isinstance(target, ast.Attribute)
                    else None
                )
                if callee is not None and callee in functions:
                    queue.append(callee)
    return tables, visited, statements


def evaluate(
    state: SchemaState,
    reach: ErasureReach,
    *,
    exemptions: dict[str, str] | None = None,
    entrypoint_exemptions: dict[str, dict[str, str]] | None = None,
) -> list[str]:
    """Every failure the live schema deserves. Pure — tests feed it synthetic states."""
    exempt = dict(ERASURE_EXEMPT if exemptions is None else exemptions)
    per_entry = {
        entry: dict(tables)
        for entry, tables in (
            ENTRYPOINT_EXEMPT if entrypoint_exemptions is None else entrypoint_exemptions
        ).items()
    }
    failures: list[str] = []

    # 1. PER ENTRYPOINT: every in-scope table is reached by THAT erasure, exempt from
    #    every erasure, or registered against THAT entrypoint with a reason. Asked once
    #    per certificate, because there is one certificate per entrypoint and a union
    #    answers whichever question is easier (module docstring).
    for entrypoint in sorted(reach.by_entrypoint):
        reached = reach.by_entrypoint[entrypoint]
        registered = per_entry.get(entrypoint, {})
        for table in sorted(state.in_scope):
            if table in exempt or table in reached or table in registered:
                continue
            others = sorted(name for name, tables in reach.by_entrypoint.items() if table in tables)
            also = (
                f" It IS reached by {', '.join(others)}, which is not an answer for this "
                "one: a different erasure produces a different certificate for a "
                "different person."
                if others
                else ""
            )
            failures.append(
                f"{table}: holds a data principal's data ({state.shapes_of(table)}) and "
                f"is named by NO arm of `{entrypoint}`.{also} A certificate issued while "
                "this table still holds the record is false. Erase it, or register it in "
                f"ENTRYPOINT_EXEMPT['{entrypoint}'] with why it is correct that this "
                "erasure leaves it."
            )

    # 1b. The per-entrypoint register stays honest, both directions.
    for entrypoint, registered in sorted(per_entry.items()):
        if entrypoint not in reach.by_entrypoint:
            failures.append(
                f"{entrypoint}: ENTRYPOINT_EXEMPT names an entrypoint this scan does not "
                "walk. Remove it or add it to ERASURE_ENTRYPOINTS — an exemption against "
                "an entrypoint nobody evaluates is enforced by nothing."
            )
            continue
        for table, reason in sorted(registered.items()):
            if table not in state.all_tables:
                failures.append(
                    f"{table}: STALE {entrypoint} exemption — no such table. Remove the "
                    "entry; a dead exemption hides the next real gap."
                )
            elif table not in state.in_scope:
                failures.append(
                    f"{table}: {entrypoint} exemption for a table that carries no "
                    "subject-linked column, so nothing here would have asked about it."
                )
            if table in reach.by_entrypoint[entrypoint]:
                failures.append(
                    f"{table}: registered as out of reach of `{entrypoint}` and also "
                    "reached by it. One of the two is wrong, and a reviewer cannot tell "
                    "which."
                )
            if table in exempt:
                failures.append(
                    f"{table}: registered BOTH in ERASURE_EXEMPT (no erasure reaches it) "
                    f"and in ENTRYPOINT_EXEMPT['{entrypoint}'] (this one does not, the "
                    "other does). Those say different things; keep the true one."
                )
            if len(reason.strip()) < MIN_EXEMPTION_REASON:
                failures.append(
                    f"{table}: {entrypoint} exemption reason is too thin to review "
                    f"({reason.strip()!r}). State what the other erasure does with it and "
                    "why this one correctly does not."
                )

    # 2. The register stays honest, both directions — `check_rls_coverage`'s rule 4. A dead
    #    exemption is worse than no exemption: it reads as a considered decision about a
    #    table, and it hides the next real gap behind a name nobody rechecks.
    for table, reason in sorted(exempt.items()):
        if table not in state.all_tables:
            failures.append(
                f"{table}: STALE erasure exemption — no such table. Remove the entry; a "
                "dead exemption hides the next real gap."
            )
        elif table not in state.in_scope:
            failures.append(
                f"{table}: erasure exemption for a table that carries no subject-linked "
                "column, so nothing here would have asked about it. Remove the entry — a "
                "register that answers questions nobody asked is one nobody reads."
            )
        if table in reach.tables:
            failures.append(
                f"{table}: listed as ERASURE_EXEMPT and also reached by an erasure arm. "
                "One of the two is wrong, and a reviewer cannot tell which."
            )
        if len(reason.strip()) < MIN_EXEMPTION_REASON:
            failures.append(
                f"{table}: erasure exemption reason is too thin to review "
                f"({reason.strip()!r}). State whose data it is and why erasing it would "
                "be wrong or impossible."
            )
    return failures


def main() -> int:
    reach = erasure_reach()
    # THE BLIND-SPOT ARM RUNS FIRST, and it exits 2 rather than 1 (`check_metadata_columns`'
    # convention): "I could not see my subject" is a different answer from "I looked and
    # this is wrong", and a guard that cannot tell them apart is one whose green means
    # nothing. An empty or truncated scan would otherwise report every table as uncovered,
    # which reads as noise and gets exempted away.
    missing_anchors = sorted(COVERAGE_ANCHORS - reach.tables)
    if reach.blind_spots or missing_anchors:
        print("ERASURE COVERAGE: REFUSED TO SCORE")
        for blind in reach.blind_spots:
            print(f"  - {blind}")
        if missing_anchors:
            print(
                f"  - the erasure walk found {len(reach.tables)} table(s) and none of "
                f"{missing_anchors}. Those tables are erased by code this file can no "
                "longer see, so every verdict below would be about the scan and not "
                "about the tree."
            )
        return 2

    url = os.environ.get("ALEMBIC_DATABASE_URL") or os.environ.get("DATABASE_URL", "")
    engine = create_engine(url.replace("+asyncpg", "+psycopg"))
    try:
        state = fetch_state(engine)
    finally:
        engine.dispose()

    failures = evaluate(state, reach)
    if failures:
        print("ERASURE COVERAGE: FAIL")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    per_entry = " · ".join(
        f"{entrypoint} reaches {len(state.in_scope & tables)}"
        f"/{len(ENTRYPOINT_EXEMPT.get(entrypoint, {}))} registered"
        for entrypoint, tables in sorted(reach.by_entrypoint.items())
    )
    print(
        f"ERASURE COVERAGE: OK ({len(state.in_scope)} subject-linked tables; "
        f"{per_entry}; {reach.statements} statements across {len(reach.visited)} "
        f"functions; {len(ERASURE_EXEMPT)} exempt from every arm)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
