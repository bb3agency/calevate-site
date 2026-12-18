"""The "needs attention" queue (SURFACES §2b).

Everything this platform refuses to do quietly ends up here. That is the design claim
and it is worth stating plainly: the compliance gate blocks dials, the DNC list ends
campaigns' contacts, endpoints reject deliveries, and campaigns pause — and every one
of those is *correct behaviour* that nonetheless leaves a human with something to
decide. A product that enforces rules without surfacing their consequences reads as
broken (SURFACES §2b: "blocked features visibly explained").

Each source is its own small query rather than one clever UNION. They have different
shapes, different fixes and different urgencies, and a union would force them into a
lowest-common-denominator row that helps nobody. The cost is a handful of indexed
counts per page load, against tables the tenant's own RLS already scopes.

**A count and a page are different questions, and every source answers both.** Each
query carries `count(*) OVER ()` beside its rows — the size of the set the page was
drawn FROM, not the size of the page — because the badge, the "showing N of M" sentence
and the operator reading them are all asking how much there IS. See `attention_queue`
for why that is one query per source rather than two, and for the bug it replaces.

Deliberately NOT here: anything the client cannot act on. A failed engine webhook is
our problem and belongs in ops alerting, not in a business owner's queue.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.extraction import owner_step

from apps.api.agents.call_outcomes import outcome_lead_move
from apps.api.agents.service import NEEDS_A_NUMBER_RULES
from apps.api.agents.where_it_works import AGENT_REF_COLUMN, engine_of_ref
from apps.api.billing.display import display_inr
from apps.api.billing.plans import IST
from apps.api.billing.service import low_balance_line
from apps.api.campaigns.service import campaigns_stopped_by_their_number
from apps.api.compliance.caller_memory import MEMORY_ON_SQL
from apps.api.compliance.models import RIGHTS_REMINDER_DAYS
from apps.api.core.logging import get_logger
from apps.api.crm.lead_definition import BECAME_LEADS_SQL, REAL_CALL_SQL
from apps.api.crm.schemas import AttentionKind
from apps.api.crm.stage_labels import stage_labels
from apps.api.db.session import session_tenant
from apps.api.engine.hosted_platform import remembers_callers
from apps.api.integrations.service import DELIVERY_TIMEOUT_S, EVENT_WORDS
from apps.api.tenancy.caller_words import CallerWords, caller_words_for
from apps.workers.redaction import redact

log = get_logger(__name__)

# How far back the queue looks. A blocked dial from last month is history, not a
# to-do; leaving it in the list is how a queue becomes wallpaper nobody reads.
WINDOW_DAYS = 14

# How many rows EACH source fetches, and how many the merged queue returns. One number
# for both on purpose: the newest N of a merge can all come from a single source, so a
# source capped below the merged limit would make "the N most recent" false — the screen
# would print a stale row above a newer one nobody fetched. `attention_queue` passes its
# own limit down for the same reason, so the property holds at every limit the route
# allows (1..100), not just at the default.
DEFAULT_LIMIT = 50

# Rules the CLIENT can do something about, mapped to what they should do. A rule
# missing from here still appears — with its raw name — because silently dropping an
# item is worse than showing one whose copy we have not written yet.
BLOCK_REMEDIES: dict[str, str] = {
    "dnc": "This person asked not to be called. Nothing to do — we will not dial them.",
    "calling_hours": "Outside 9am to 9pm. We will try again in the next window.",
    "spend_cap": "Your monthly cap is reached. Raise your own cap, or ask us, to resume.",
    "platform_fee_overdue": (
        "This month's platform fee is unpaid. Pay it on the Billing page and calling resumes "
        "at once. Incoming calls are not affected."
    ),
    # ⚠ **THE INBOUND SENTENCE IS REVERSED AS OF 8 SEP 2026, AND THIS ENTRY USED TO SAY
    # THE OPPOSITE.** It read "People calling you still get through — a low balance never
    # blocks an incoming call, though answering one does use credit like any other", which
    # was true of the code that day and is now false in the direction that matters most: a
    # client would read it, do nothing, and their phone would be turning callers away.
    #
    # The founder's decision: at a balance of zero or below the agents stop answering and
    # the caller hears a short neutral message
    # (`agents.service.CREDIT_STOP_MESSAGE`). So this is now the most consequential
    # sentence on the screen, and it leads with the consequence rather than a reassurance
    # that no longer holds.
    #
    # IT SAYS WHAT THE CALLER HEARS, AND IT SAYS WHAT WE DO NOT TELL THEM. A client whose
    # phone has gone quiet will assume the worst — that their customers got a dead line, or
    # were told the business has not paid — and both of those would be OUR reputational
    # damage to their name. The one sentence that answers it is that the message gives no
    # reason, so it is here, in the client's own words, on the screen they check first.
    #
    # AND IT SAYS THAT TOPPING UP IS ENOUGH. There is no support ticket, no republish and
    # no human in the loop: the top-up itself brings the phone back
    # (`billing.service.record_entry` → `workers/inbound_cutover.py`). A client who does
    # not know that will ring us at 9pm, and the answer is one they should never have
    # needed to ask for.
    #
    # The client console carries the same facts in the same order; a client must not get
    # two accounts of one event on two screens.
    "no_credits": (
        "Your credit ran out, so we have stopped making outgoing calls and your agents "
        "are no longer answering incoming ones — callers hear a short apology that gives "
        "no reason and says nothing about your account. Top up and both start again "
        "straight away."
    ),
    "no_form_consent": "The form did not confirm permission to call. Add the consent "
    "checkbox to your form, or call them yourself.",
    "agent_not_live": "Your agent is not published yet.",
    # Refusals of the dial itself, which a new lead now keeps (`ingest.service.ingest_lead`).
    "agent_not_published": "Your agent is not published yet.",
    # D-1019: the agent works nowhere that can place the call.
    "no_assignment_to_call_through": (
        "Your agent is not working anywhere that can place this call. Start a campaign or "
        "put an inbound line live for it."
    ),
    "engine_rejected": (
        "The phone system would not place this call, so nobody was rung. Call them yourself, "
        "or ask us to look."
    ),
    "carrier_dial_precondition_failed": (
        "We could not read the agent's opening line, so we did not dial. Check the opening "
        "line and save it again."
    ),
    # Pushed lead sources (D-942, `ingest/portals.py`).
    "marked_do_not_call": "Your CRM marks this person do-not-call, so we did not ring them.",
    "not_a_direct_enquiry": (
        "This was a bought lead or a catalogue view, not an enquiry sent to you, so we do "
        "not call it. Call them yourself if you have their permission."
    ),
    "enquiry_window_closed": (
        "This enquiry reached us more than seven days after it was made, which is too late "
        "to call about it."
    ),
    "big_red_switch": "Outgoing calls are paused platform-wide. We are on it.",
    "disclosure_missing": "The agent has no AI disclosure line, so it may not dial.",
}


@dataclass(frozen=True, slots=True)
class AttentionItem:
    # Typed against the response model's own union (`crm.schemas.AttentionKind`) rather
    # than `str`: a fifth kind added here without being declared there is now a mypy
    # error, instead of a 500 when `extra="forbid"` meets it at serialization time.
    kind: AttentionKind
    id: str
    title: str
    detail: str
    rule: str | None
    occurred_at: Any
    href: str | None = None


@dataclass(frozen=True, slots=True)
class AttentionSource:
    """One source's newest rows, and the TRUE size of the set they were drawn from.

    Modelled on `crm.service.LeadPage`, which pairs a page with the numbers that
    describe what it is a page OF, and for the same reason: the moment a caller has to
    derive the second from the first, it derives it wrong the instant the page is capped.
    """

    kind: AttentionKind
    # The newest `limit` rows. Capped, and honestly so — `total` says by how much.
    items: list[AttentionItem]
    # Everything this source's predicate matches, cap or no cap. What the nav badge
    # counts and what the "showing N of M" sentence divides by.
    total: int


def _matching(rows: Sequence[Any]) -> int:
    """The `count(*) OVER () AS matching` every source's query carries on each row.

    Postgres evaluates window functions after WHERE/GROUP BY/HAVING and BEFORE
    ORDER BY/LIMIT, so this is the whole matching set even when the row it rode in on is
    one of `limit`. No rows means nothing matched, which is the one case where the count
    cannot be read off a row and is the only value it could have: 0.
    """
    return int(rows[0].matching) if rows else 0


async def blocked_leads(session: AsyncSession, *, limit: int = DEFAULT_LIMIT) -> AttentionSource:
    """Leads whose dial the compliance gate refused (FLOWS §4).

    The lead landed — that is the module's whole promise — and the timeline says which
    rule stopped the call. This turns "why didn't anyone ring them?" from a support
    ticket into a line the owner can read.
    """
    rows = (
        await session.execute(
            text(
                "SELECT e.id, e.lead_id, e.payload, e.created_at, l.name, l.phone_e164, "
                "  count(*) OVER () AS matching "
                "FROM lead_events e JOIN leads l ON l.id = e.lead_id "
                "WHERE e.type = 'note' AND e.payload->>'kind' = 'blocked' "
                f"  AND e.created_at > now() - interval '{WINDOW_DAYS} days' "
                "  AND l.deleted_at IS NULL AND l.status = 'new' "
                "ORDER BY e.created_at DESC LIMIT :limit"
            ),
            {"limit": limit},
        )
    ).all()
    items: list[AttentionItem] = []
    for row in rows:
        rule = str((row[2] or {}).get("rule") or "unknown")
        # The captured NAME, falling back to the number in full — this row's whole
        # purpose is "ring this person back", and a title nobody can dial is a to-do
        # nobody can do (D-436). `title` is rendered, never logged: `AttentionItem`
        # goes to the response model and nowhere near `get_logger`.
        who = row[4] or row[5]
        items.append(
            AttentionItem(
                kind="lead_blocked",
                id=str(row[1]),
                title=f"{who} was not called",
                detail=block_remedy(rule),
                rule=rule,
                occurred_at=row[3],
                href="/leads",
            )
        )
    return AttentionSource(kind="lead_blocked", items=items, total=_matching(rows))


def block_remedy(rule: str) -> str:
    """What the client is told about a blocked dial — never the rule's WIRE NAME.

    The fallback used to be `f"Blocked by the {rule} rule."`, which put a snake_case
    identifier (`no_form_consent`, `dnc_tenant`) on a business owner's screen. That is
    banned across this product: an identifier is a fact about our code, it is not
    actionable, and a client cannot tell a rule name from an error.

    An unmapped rule is OUR defect rather than the client's, so it is also an operator
    log line: it means a refusal shipped without copy, and nothing else would report it.
    The rule NAME is logged (it is not PII — hard rule 6 is about numbers, transcripts
    and extraction payloads) and the tenant is not named here, because the caller has
    the tenant in scope and this is a statement about a missing sentence, not about a
    client.
    """
    remedy = BLOCK_REMEDIES.get(rule)
    if remedy is not None:
        return remedy
    log.warning("attention_block_remedy_missing", extra={"rule": rule})
    return (
        "This call was stopped by one of our safety checks. We are looking at it — "
        "there is nothing for you to do."
    )


# What a failed SHEETS delivery means, in the words of the person who has to fix it.
# Keyed by the authored reason codes in `apps/workers/sheets_sync.py` and
# `apps/workers/google_sheets.py` — never by vendor prose, which is untrusted text that
# can quote the lead row we handed Google (hard rule 6).
#
# Every one of these is a sentence a business owner can act on WITHOUT a support call,
# which is the entire test for whether a row belongs in this queue. The ones they cannot
# act on say so and name us as the party who must, rather than leaving a red row with an
# error code on it and no next step.
SHEET_FAILURE_REMEDIES: dict[str, str] = {
    "sheet_not_shared": (
        "Your Google account has not given WHYB Voice this spreadsheet. On the Integrations "
        "page, choose the spreadsheet again in Google's file picker."
    ),
    "spreadsheet_not_found": (
        "That spreadsheet no longer exists, or it was moved to a different account. "
        "Create the endpoint again with the new link."
    ),
    "worksheet_not_found": (
        "The tab we were told to write to is not in that spreadsheet any more. Rename "
        "it back, or set the endpoint up again with the tab you are using now."
    ),
    "no_credential_ref": (
        "This sheet has no Google account connected. Connect Google Sheets on the "
        "Integrations page, then set this sheet up again."
    ),
    "google_auth_failed": (
        "Your Google account stopped letting WHYB Voice write to your sheets. Disconnect "
        "Google Sheets on the Integrations page and connect it again."
    ),
    "google_rate_limited": (
        "Google was busy and would not take the row. We will keep trying; no action "
        "needed unless this repeats for hours."
    ),
    "google_unavailable": (
        "Google Sheets was unavailable. We will keep trying; no action needed unless "
        "this repeats for hours."
    ),
    "google_deadline_exceeded": (
        "Google took too long to accept the row, so we stopped waiting rather than hold "
        "up your other leads. We will keep trying; no action needed unless this repeats."
    ),
    "dedupe_probe_failed": (
        "We could not check your sheet before writing, so we did not write — that is "
        "deliberate, it prevents a duplicate row. We will try again."
    ),
    "dev_sink_refused_outside_local": (
        "Google Sheets delivery is misconfigured on our side — nothing for you to do. "
        "We have been alerted."
    ),
    "no_spreadsheet_configured": (
        "This endpoint has no valid spreadsheet link. Set it up again with the URL from "
        "your browser while the sheet is open."
    ),
}


#: A failed LeadSquared write (D-942), keyed by `integrations/leadsquared.py`'s codes.
LEADSQUARED_FAILURE_REMEDIES: dict[str, str] = {
    "leadsquared_auth_failed": (
        "LeadSquared refused your keys. Copy the access key and secret key again from "
        "LeadSquared (Settings → API and Webhooks) and reconnect it on the Integrations page."
    ),
    "leadsquared_not_connected": (
        "This LeadSquared connection has no keys we can use. Remove it and connect "
        "LeadSquared again on the Integrations page."
    ),
    "leadsquared_rejected": (
        "LeadSquared would not save this lead. Check that the field names you gave match "
        "fields in your LeadSquared account."
    ),
    "leadsquared_no_phone": "This lead has no phone number, so LeadSquared had nothing to match.",
    "leadsquared_nothing_to_write": (
        "No LeadSquared field was chosen for call results, so there was nothing to write. "
        "Choose one on the Integrations page."
    ),
}


#: Where each kind of destination is, as the owner names it.
_DELIVERY_PLACE: dict[str, str] = {
    "google_sheets": "your spreadsheet",
    "leadsquared": "LeadSquared",
}


def delivery_title(kind: str, event_type: str) -> str:
    """`A new lead did not reach your spreadsheet`: the event in the owner's words
    (`integrations.service.EVENT_WORDS`), never its wire name."""
    what = EVENT_WORDS.get(event_type, "An update")
    return f"{what} did not reach {_DELIVERY_PLACE.get(kind, 'your system')}"


def _sheet_failure_detail(reason: str | None) -> str:
    """One sheets failure → one sentence. Unknown codes degrade to something honest.

    A reason we have not written copy for still produces a row that says what happened
    and who is dealing with it, rather than an empty detail or the raw code — the same
    reasoning as `BLOCK_REMEDIES` falling through to the rule name.
    """
    if reason and reason in SHEET_FAILURE_REMEDIES:
        return SHEET_FAILURE_REMEDIES[reason]
    if reason and reason.startswith("provider_not_implemented"):
        return (
            "Google Sheets delivery is not switched on for this account yet — nothing "
            "for you to do. We have been alerted."
        )
    return (
        "We could not write the row to your spreadsheet. Check that Google Sheets is still "
        "connected on the Integrations page, or contact support."
    )


#: Statuses a receiver answers when the request itself is wrong; the worker does not retry
#: them (`workers/outbound_webhooks.TRANSIENT_CLIENT_STATUS` names the 4xx it does retry).
_RETRIED_4XX = frozenset({408, 425, 429})

#: httpx timeout types and asyncio's, as `integrations.service.deliver` records them.
_TIMEOUTS = frozenset(
    {"TimeoutError", "ConnectTimeout", "ReadTimeout", "WriteTimeout", "PoolTimeout"}
)


def _webhook_failure_detail(source: str | None, reason: str | None, attempts: int) -> str:
    """One failed webhook delivery → what happened at the client's endpoint, in words.

    `source` is `http_<status>` when the endpoint answered and bare `http` when it did not;
    `reason` is then an exception type or one of our egress refusal codes
    (`integrations/egress_guard`), where nothing was sent at all. Neither is shown raw.
    """
    tries = "once" if attempts == 1 else f"{attempts} times"
    status = source.removeprefix("http_") if source and source.startswith("http_") else ""
    if status.isdigit():
        code = int(status)
        if 400 <= code < 500 and code not in _RETRIED_4XX:
            return (
                f"Your endpoint refused it with HTTP {code}, so we did not try again. Check "
                "the address and that it accepts our signed POST."
            )
        return (
            f"Your endpoint answered HTTP {code} each time (we tried {tries}). Check that "
            "it is up and answers with a 2xx status."
        )
    if reason and reason.startswith("webhook_url_"):
        return (
            "Nothing was sent: your endpoint's address does not lead to a public server we "
            "may send to. Check the address on the Integrations page."
        )
    if reason in _TIMEOUTS:
        return (
            f"Your endpoint did not answer within {DELIVERY_TIMEOUT_S:g} seconds "
            f"(we tried {tries}). Check that it is reachable and answers quickly."
        )
    return (
        f"We could not connect to your endpoint (we tried {tries}). Check that it is "
        "reachable from the internet."
    )


def delivery_failure_detail(
    *, kind: str, source: str | None, reason: str | None, attempts: int
) -> str:
    """One failed delivery → what the owner can do about it, worded for its kind."""
    if kind == "google_sheets":
        return _sheet_failure_detail(reason)
    if kind == "leadsquared":
        return LEADSQUARED_FAILURE_REMEDIES.get(
            str(reason),
            "LeadSquared did not accept it after several tries. We keep the lead here; "
            "check that LeadSquared is up, then send it again from the delivery log.",
        )
    return _webhook_failure_detail(source, reason, attempts)


#: Why a delivery was deliberately not sent (`skipped`) or is being kept (`held`), by the
#: reason the worker recorded.
DELIVERY_NOT_SENT_WORDS: dict[str, str] = {
    "leadsquared_no_phone": LEADSQUARED_FAILURE_REMEDIES["leadsquared_no_phone"],
    "leadsquared_not_in_this_call": (
        "This call did not capture any of the details you chose to send to LeadSquared."
    ),
    "endpoint_paused": (
        "This destination is paused after three days of failures. Resume it to send this."
    ),
    "recording_opt_in_withdrawn": "You stopped sending recording links to this destination.",
    "recording_unavailable": "The recording is no longer kept, so there was no link to send.",
}


def delivery_why(
    *, status: str | None, kind: str, source: str | None, reason: str | None, attempts: int
) -> str | None:
    """The delivery log's "Why?" for a row that did not arrive, or None for one that did
    or is still being tried."""
    if status == "failed":
        return delivery_failure_detail(
            kind=kind, source=source, reason=reason, attempts=max(attempts, 1)
        )
    if status in ("skipped", "held"):
        if reason is None:
            return "This destination was switched off before it was sent."
        return DELIVERY_NOT_SENT_WORDS.get(reason)
    return None


async def failed_deliveries(
    session: AsyncSession, *, limit: int = DEFAULT_LIMIT
) -> AttentionSource:
    """Outbound deliveries that did not arrive (D-23) — BOTH kinds, worded per kind.

    Scoped through `outbound_webhooks` because `webhook_deliveries` has no RLS policy
    of its own by design — see migration 4be32bf3d12c. That join is also what makes the
    per-kind wording possible: `kind` lives on the endpoint, not on the delivery.

    The two kinds fail in genuinely different ways and the copy has to follow. A webhook
    failure is a statement about a server the client operates ("returns 2xx"); a sheets
    failure is usually a statement about a SHARING decision they made in a Google UI, and
    telling them to check their HTTP status codes would be advice about a thing they do
    not have. Same queue, same query, same row shape — only the sentence differs.
    """
    rows = (
        await session.execute(
            text(
                "SELECT d.id, d.event_type, d.attempts, d.last_at, d.source, w.kind, d.reason, "
                "  count(*) OVER () AS matching "
                "FROM webhook_deliveries d JOIN outbound_webhooks w ON w.id = d.endpoint_id "
                "WHERE d.direction = 'out' AND d.status = 'failed' "
                f"  AND d.last_at > now() - interval '{WINDOW_DAYS} days' "
                "ORDER BY d.last_at DESC LIMIT :limit"
            ),
            {"limit": limit},
        )
    ).all()
    items: list[AttentionItem] = []
    for delivery_id, event_type, attempts, last_at, source, kind, reason, _matched in rows:
        title = delivery_title(str(kind), str(event_type))
        detail = delivery_failure_detail(
            kind=str(kind), source=source, reason=reason, attempts=int(attempts or 1)
        )
        # `rule` is what the client-facing screens group and filter on. Naming the reason
        # here is what lets a support person see six identical `sheet_not_shared` rows and
        # fix one thing.
        if kind == "google_sheets":
            rule = reason if reason in SHEET_FAILURE_REMEDIES else None
        elif kind == "leadsquared":
            rule = reason if reason in LEADSQUARED_FAILURE_REMEDIES else None
        else:
            rule = None
        items.append(
            AttentionItem(
                kind="delivery_failed",
                id=str(delivery_id),
                title=title,
                detail=detail,
                rule=rule,
                occurred_at=last_at,
                href="/integrations",
            )
        )
    return AttentionSource(kind="delivery_failed", items=items, total=_matching(rows))


async def stalled_campaigns(
    session: AsyncSession, *, limit: int = DEFAULT_LIMIT
) -> AttentionSource:
    """Campaigns that are paused, running with nothing left they can dial, or stopped by the
    number they would ring from.

    A campaign whose remaining contacts are all `dnc_blocked` or `failed` will never
    finish on its own and will never dial again — from the dashboard it looks busy, and
    that silence is exactly what this queue exists to break.

    **"Stalled" is a HAVING clause, not a Python `continue`.** It used to be the latter,
    and a predicate applied after LIMIT is wrong twice over: a healthy running campaign
    burned one of the `limit` slots on its way to being discarded, so an account with 60
    busy campaigns and 3 stalled ones could show none of the 3 — and no count taken from
    the query could be the count of stalled campaigns, because the query did not select
    them. In SQL, both the page and `count(*) OVER ()` are about the same set.
    """
    rows = (
        await session.execute(
            text(
                "SELECT c.id, c.name, c.status, c.updated_at, "
                "  count(cc.id) FILTER (WHERE cc.status = 'pending') AS pending, "
                "  count(cc.id) FILTER (WHERE cc.status = 'dnc_blocked') AS blocked, "
                "  count(*) OVER () AS matching "
                "FROM campaigns c LEFT JOIN campaign_contacts cc ON cc.campaign_id = c.id "
                "WHERE c.status IN ('paused', 'running') "
                "GROUP BY c.id "
                # Paused, or running with nothing dialable left. `count(...)` is never
                # NULL, so a campaign with no contacts at all satisfies `= 0` and is
                # reported — a running campaign with an empty list is stalled by any
                # reading. HAVING runs BEFORE the window, so `matching` counts the
                # campaigns that survive it, not the ones that were considered.
                "HAVING c.status = 'paused' "
                "   OR count(cc.id) FILTER (WHERE cc.status = 'pending') = 0 "
                "ORDER BY c.updated_at DESC LIMIT :limit"
            ),
            {"limit": limit},
        )
    ).all()
    items: list[AttentionItem] = []
    for campaign_id, name, status, updated_at, pending, blocked, _matched in rows:
        if status == "paused":
            detail = f"Paused with {pending} contacts still to call."
        else:
            detail = (
                f"Running, but nothing left to dial — {blocked} numbers are on the "
                "do-not-call list."
                if blocked
                else "Running, but every contact has been attempted."
            )
        items.append(
            AttentionItem(
                kind="campaign_stalled",
                id=str(campaign_id),
                title=f"Campaign “{name}” is not making calls",
                detail=detail,
                rule=status,
                occurred_at=updated_at,
                href="/campaigns",
            )
        )
    stopped = await campaigns_stopped_by_their_number(
        session, tenant_id=await session_tenant(session)
    )
    items += [
        AttentionItem(
            kind="campaign_stalled",
            id=str(campaign.id),
            title=f"Campaign “{campaign.name}” is not making calls",
            detail=(
                "It has no number that can make calls. It goes on by itself once you have one."
                if campaign.rule in NEEDS_A_NUMBER_RULES
                else "Confirm the number it calls from, and it goes on by itself."
            ),
            rule=campaign.rule,
            occurred_at=campaign.since,
            href=("/phone-number" if campaign.rule in NEEDS_A_NUMBER_RULES else "/verify-business"),
        )
        for campaign in stopped
    ]
    return AttentionSource(
        kind="campaign_stalled",
        items=sorted(items, key=lambda item: item.occurred_at, reverse=True)[:limit],
        total=_matching(rows) + len(stopped),
    )


async def knowledge_waiting(
    session: AsyncSession, *, limit: int = DEFAULT_LIMIT
) -> AttentionSource:
    """Knowledge the client submitted that we rejected (FLOWS §7).

    `pending_approval` is deliberately excluded: waiting for us is not the client's
    to-do, and putting it here would make our review queue look like their backlog.
    """
    rows = (
        await session.execute(
            text(
                "SELECT id, name, updated_at, rejection_reason, count(*) OVER () AS matching "
                "FROM kb_sources "
                f"WHERE status = 'rejected' AND updated_at > now() - interval '{WINDOW_DAYS} days' "
                "ORDER BY updated_at DESC LIMIT :limit"
            ),
            {"limit": limit},
        )
    ).all()
    return AttentionSource(
        kind="kb_rejected",
        items=[
            AttentionItem(
                kind="kb_rejected",
                id=str(row[0]),
                title=f"“{row[1]}” was not added to your agent",
                detail=str(row[3] or "No note was left."),
                rule=None,
                occurred_at=row[2],
                href="/knowledge",
            )
            for row in rows
        ],
        total=_matching(rows),
    )


#: What the client is told when their agents have stopped answering, and the ONE action
#: that undoes it. Split out of `BLOCK_REMEDIES` because that map answers "why was this
#: DIAL refused" and this answers "why is my phone quiet" — the same cause, two different
#: questions, and a client with no outbound traffic at all never sees the first one.
INBOUND_STOPPED_DETAIL = (
    "Your calling credit ran out, so this agent is not answering incoming calls. Callers "
    "hear a short apology that gives no reason and says nothing about your account. Top "
    "up and it starts answering again straight away."
)


async def inbound_stopped(session: AsyncSession, *, limit: int = DEFAULT_LIMIT) -> AttentionSource:
    """Agents that have stopped answering their number because the wallet is empty.

    **THE ONE SOURCE THAT IS NOT WINDOWED, AND THAT IS THE POINT.** Every other source here
    is a fortnight of history, because a blocked dial from last month is wallpaper. This
    one is a LIVE STATE: the client's phone is not being answered as they read the screen,
    and it will still not be answered tomorrow. Ageing it out would take the row away while
    the silence continued, which is the failure this queue exists to prevent.

    **READ OFF `agents.inbound_silenced_at`, NOT off the balance.** The column is what the
    ENGINE was observed to hold (`agents/models.py` argues its shape), so this screen says
    what a caller would actually hear rather than what our policy says they should — if a
    vendor write failed and an agent is still answering normally, this row does not appear
    and an operator has an alarm instead. The alternative — deriving it from
    `credits_exhausted` — would render a confident "your phone is silent" over an agent
    that is cheerfully taking bookings.

    It disappears without anybody clearing it: the top-up republishes the agent and clears
    the column in the same act (`workers/inbound_cutover.py`).
    """
    rows = (
        await session.execute(
            text(
                "SELECT id, name, inbound_silenced_at, count(*) OVER () AS matching "
                # A line the healer is holding is explained by its own notice (D-701),
                # not by the wallet.
                "FROM agents WHERE inbound_silenced_at IS NOT NULL AND status = 'live' "
                "AND inbound_silence_reason IS DISTINCT FROM 'healer' "
                "AND deleted_at IS NULL AND archived_at IS NULL "
                "ORDER BY inbound_silenced_at DESC, id LIMIT :limit"
            ),
            {"limit": limit},
        )
    ).all()
    return AttentionSource(
        kind="inbound_stopped",
        items=[
            AttentionItem(
                kind="inbound_stopped",
                id=str(row[0]),
                title=f"“{row[1]}” has stopped answering calls",
                detail=INBOUND_STOPPED_DETAIL,
                # The same machine name the dial gate refuses under, so a screen that
                # groups by rule puts the two halves of one event together.
                rule="no_credits",
                occurred_at=row[2],
                href="/credits",
            )
            for row in rows
        ],
        total=_matching(rows),
    )


#: What the client is told about an action whose connection is gone or refused (D-700). The
#: agent already said "I can't do that right now" to the caller; this is the other half.
ACTION_BROKEN_DETAIL = (
    "The agent could not use this action on a call because the account it needs is not "
    "connected or no longer accepts the connection. Callers are told it cannot be done "
    "right now. Reconnect the account on the Integrations screen, then test the action."
)
#: Outcomes of a run that mean the connection is the problem
#: (`actions/in_call.CONNECTION_BROKEN`, spelled here to keep crm off the actions package).
_BROKEN_OUTCOMES = ("no_credential", "credential_unusable", "auth_failed")


async def broken_actions(session: AsyncSession, *, limit: int = DEFAULT_LIMIT) -> AttentionSource:
    """Switched-on actions whose connection is gone (a LIVE state, like `inbound_stopped`),
    or whose latest run in the window failed on its connection."""
    rows = (
        await session.execute(
            text(
                "WITH latest AS ("
                " SELECT DISTINCT ON (tool_id) tool_id, status, created_at"
                " FROM action_invocations"
                " WHERE created_at > now() - make_interval(days => :window)"
                " ORDER BY tool_id, created_at DESC),"
                " broken AS ("
                " SELECT t.id, t.name, a.name AS agent, l.created_at AS at"
                " FROM latest l JOIN action_tools t ON t.id = l.tool_id"
                " JOIN agents a ON a.id = t.agent_id"
                " WHERE l.status = ANY(:outcomes) AND t.enabled AND a.deleted_at IS NULL"
                " UNION"
                " SELECT t.id, t.name, a.name, t.updated_at"
                " FROM action_tools t JOIN agents a ON a.id = t.agent_id"
                " WHERE t.enabled AND t.credential_id IS NULL AND a.deleted_at IS NULL"
                " AND (t.kind IN ('whatsapp', 'calendar', 'payment_link', 'crm')"
                "      OR (t.kind = 'caller_lookup' AND t.provider IN ('zoho', 'hubspot'))))"
                " SELECT DISTINCT ON (id) id, name, agent, at, count(*) OVER () AS matching"
                " FROM broken ORDER BY id, at DESC LIMIT :limit"
            ),
            {"window": WINDOW_DAYS, "outcomes": list(_BROKEN_OUTCOMES), "limit": limit},
        )
    ).all()
    return AttentionSource(
        kind="action_broken",
        items=[
            AttentionItem(
                kind="action_broken",
                id=str(row[0]),
                title=f"“{row[1]}” on “{row[2]}” cannot run",
                detail=ACTION_BROKEN_DETAIL,
                rule="connection",
                occurred_at=row[3],
                href="/integrations",
            )
            for row in rows
        ],
        total=_matching(rows),
    )


#: Failed calls are news rather than a backlog: two days, not the fortnight, so a bad morning
#: on a campaign does not sit on the bell for two weeks after it has been looked at.
FAILED_CALL_DAYS = 2


#: What a goal-reached row asks of the owner. Neutral on purpose: what the goal was is the
#: business's own outcome label, in the title.
GOAL_REACHED_DETAIL = "Open the lead to follow up while it is fresh."


def goal_title(
    name: str | None,
    outcome_label: str | None,
    words: CallerWords,
    stages: Mapping[str, str] | None = None,
) -> str:
    """A goal-reached row's title in the business's own words: the outcome its agent ended
    the call on ("Ravi: App installed successfully"), else the business's own name for the
    goal stage, else the neutral "reached a goal". Never "hot lead": `hot` is the platform's
    key, and a business that sells nothing has none."""
    who = " ".join((name or "").split()) or f"A {words.caller}"
    label = " ".join((outcome_label or "").split()) or (stages or {}).get("hot", "")
    if label:
        return f"{who}: {label}"
    return f"{who} reached a goal"


async def goal_outcome_labels(session: AsyncSession, lead_ids: Sequence[Any]) -> dict[Any, str]:
    """Each lead's latest call that ended on a goal outcome, as that outcome's label. Whether
    an outcome is a goal is read from the agent's own list (`outcome_lead_move`), as every
    other goal count does, because the call keeps only the key and label."""
    if not lead_ids:
        return {}
    rows = (
        await session.execute(
            text(
                "SELECT c.lead_id, c.business_outcome, c.business_outcome_label, "
                "a.business_outcomes FROM calls c JOIN agents a ON a.id = c.agent_id "
                "WHERE c.lead_id = ANY(:ids) AND c.business_outcome IS NOT NULL "
                "ORDER BY c.created_at DESC"
            ),
            {"ids": list(lead_ids)},
        )
    ).all()
    labels: dict[Any, str] = {}
    for lead_id, key, label, outcomes in rows:
        if lead_id not in labels and label and outcome_lead_move(outcomes, key) == "hot":
            labels[lead_id] = str(label)
    return labels


async def hot_leads(session: AsyncSession, *, limit: int = DEFAULT_LIMIT) -> AttentionSource:
    """Leads at the `hot` stage in the window and still there: someone to follow up while it
    matters. Named by the outcome of the lead's latest call that reached the goal, the
    business's own words. The title is the captured name only, never the number, because
    the same item becomes a desktop notification that can show on a locked screen."""
    # Through `BECAME_LEADS_SQL`, the set the dashboard's `hot_leads_open` counts: a lead whose
    # only moves into the band were the owner's own test calls is not someone to follow up.
    # Dated by when the lead reached the stage (`status_set_at`), not `updated_at`: every call
    # touches the lead row, so a test call to a number that reached the goal weeks ago brought
    # it back as a new Goal reached item dated that minute.
    rows = (
        await session.execute(
            text(
                "SELECT l.id, l.name, COALESCE(l.status_set_at, l.updated_at) AS reached_at, "
                "count(*) OVER () AS matching "
                f"FROM leads l JOIN {BECAME_LEADS_SQL} AS bl ON bl.id = l.id "
                "WHERE l.status = 'hot' AND l.deleted_at IS NULL "
                "  AND COALESCE(l.status_set_at, l.updated_at) "
                "    > now() - make_interval(days => :window) "
                "ORDER BY reached_at DESC, l.id LIMIT :limit"
            ),
            {"window": WINDOW_DAYS, "limit": limit},
        )
    ).all()
    labels = await goal_outcome_labels(session, [row[0] for row in rows])
    words = await caller_words_for(session, await session_tenant(session)) if rows else None
    stages = await stage_labels(session) if rows else {}
    return AttentionSource(
        kind="lead_hot",
        items=[
            AttentionItem(
                kind="lead_hot",
                id=str(row[0]),
                title=goal_title(row[1], labels.get(row[0]), words or CallerWords(), stages),
                detail=GOAL_REACHED_DETAIL,
                rule=None,
                occurred_at=row[2],
                href=f"/leads/{row[0]}",
            )
            for row in rows
        ],
        total=_matching(rows),
    )


#: A "Needs you" call nobody marked handled, when it carries no next step of its own.
NEEDS_YOU_DETAIL = "Your agent could not finish this. Open the call to see what they need."


async def calls_needing_you(
    session: AsyncSession, *, limit: int = DEFAULT_LIMIT
) -> AttentionSource:
    """Calls that ended asking the business to act (`crm/outcomes`: `needs_you`), or that a
    person marked as still needing them, and that nobody has marked handled since: the same
    set as the call log's "Needs you" + "Not handled yet". The owner's own test calls are
    left out. The detail is the call's next step, redacted, because the item can become a
    desktop notification on a locked screen."""
    rows = (
        await session.execute(
            text(
                "SELECT c.id, l.name, c.next_step, c.created_at, count(*) OVER () AS matching "
                "FROM calls c LEFT JOIN leads l ON l.id = c.lead_id AND l.deleted_at IS NULL "
                "WHERE (c.outcome_tag = 'needs_you' OR c.follow_up_state = 'needs_you') "
                "  AND c.follow_up_state IS DISTINCT FROM 'resolved' "
                f"  AND {REAL_CALL_SQL} "
                "  AND c.created_at > now() - make_interval(days => :window) "
                "ORDER BY c.created_at DESC, c.id LIMIT :limit"
            ),
            {"window": WINDOW_DAYS, "limit": limit},
        )
    ).all()
    words = await caller_words_for(session, await session_tenant(session)) if rows else None
    items: list[AttentionItem] = []
    for call_id, name, next_step, created_at, _matched in rows:
        who = " ".join((name or "").split()) or f"A {(words or CallerWords()).caller}"
        step = owner_step(" ".join(redact(next_step).text.split())) if next_step else ""
        items.append(
            AttentionItem(
                kind="call_needs_you",
                id=str(call_id),
                title=f"{who} needs you",
                detail=step or NEEDS_YOU_DETAIL,
                rule=None,
                occurred_at=created_at,
                href=f"/calls/{call_id}",
            )
        )
    return AttentionSource(kind="call_needs_you", items=items, total=_matching(rows))


async def failed_calls(session: AsyncSession, *, limit: int = DEFAULT_LIMIT) -> AttentionSource:
    """Calls that ended in `failed` (not unanswered or busy, which are ordinary outcomes)."""
    rows = (
        await session.execute(
            text(
                "SELECT c.id, c.direction, l.name, c.created_at, "
                "(c.trial_call OR c.paid_test_call), count(*) OVER () AS matching "
                "FROM calls c LEFT JOIN leads l ON l.id = c.lead_id AND l.deleted_at IS NULL "
                "WHERE c.status = 'failed' AND c.forwarding_test_id IS NULL "
                # A dial refused because every line was in use never rang anybody; it is
                # retried within a minute, so it is not a failed call to report. One a person
                # placed by hand is not retried, so they are told. A campaign's dial refused for
                # our account is retried the same way, every half hour while that lasts.
                "  AND (c.not_placed_reason IS DISTINCT FROM 'lines_full' OR c.placed_by_person) "
                "  AND (c.not_placed_reason IS DISTINCT FROM 'refused' OR c.campaign_id IS NULL "
                "       OR c.placed_by_person) "
                "  AND c.created_at > now() - make_interval(days => :window) "
                "ORDER BY c.created_at DESC, c.id LIMIT :limit"
            ),
            {"window": FAILED_CALL_DAYS, "limit": limit},
        )
    ).all()
    items: list[AttentionItem] = []
    for call_id, direction, name, created_at, test_call, _matched in rows:
        who = " ".join((name or "").split()) or "a caller"
        call = "A test call" if test_call else "A call"
        title = (
            f"{call} to {who} failed" if direction == "outbound" else f"{call} from {who} failed"
        )
        items.append(
            AttentionItem(
                kind="call_failed",
                id=str(call_id),
                title=title,
                detail="The call did not go through. Open it to see what happened.",
                rule=None,
                occurred_at=created_at,
                href=f"/calls/{call_id}",
            )
        )
    return AttentionSource(kind="call_failed", items=items, total=_matching(rows))


async def low_credit(session: AsyncSession) -> AttentionSource:
    """The wallet below the client's warning line (`billing.service.low_balance_line`) — a
    LIVE state,
    read off the newest ledger entry under RLS, like the wallet screen. An account with no
    ledger entry yet has never been funded and is told about that elsewhere, not here. At
    zero or below the agents stop answering, which `inbound_stopped` says in full."""
    row = (
        await session.execute(
            text(
                "SELECT balance_after, occurred_at FROM credit_ledger "
                "ORDER BY occurred_at DESC, id DESC LIMIT 1"
            )
        )
    ).first()
    line = await low_balance_line(session, tenant_id=await session_tenant(session))
    if row is None or Decimal(str(row[0])) >= line:
        return AttentionSource(kind="credit_low", items=[], total=0)
    empty = Decimal(str(row[0])) <= 0
    item = AttentionItem(
        kind="credit_low",
        id="credit-low",
        title="Your credit has run out" if empty else "Your credit is running low",
        detail=(
            "Top up so your agents keep answering and calling."
            if empty
            else f"Below {display_inr(line)}. Top up before your calls stop."
        ),
        rule="no_credits" if empty else "low_balance",
        occurred_at=row[1],
        href="/credits",
    )
    return AttentionSource(kind="credit_low", items=[item], total=1)


#: What the client is told when their forwarded number has gone quiet (D-746).
FORWARDED_QUIET_DETAIL = (
    "Calls to this number normally reach your agent, and none has for three days. The "
    "forward on your phone may be off. Run the forwarding test again."
)


async def forwarded_line_quiet(
    session: AsyncSession, *, limit: int = DEFAULT_LIMIT
) -> AttentionSource:
    """A forwarded number that normally brings calls and has been silent for three days (a
    LIVE state, like `inbound_stopped`): the episode `forwarding/quiet.py` opened and an
    inbound call or a working test closes."""
    rows = (
        await session.execute(
            text(
                "SELECT id, e164, quiet_since, count(*) OVER () AS matching "
                "FROM forwarded_lines WHERE quiet_since IS NOT NULL "
                "ORDER BY quiet_since DESC, id LIMIT :limit"
            ),
            {"limit": limit},
        )
    ).all()
    return AttentionSource(
        kind="forwarded_line_quiet",
        items=[
            AttentionItem(
                kind="forwarded_line_quiet",
                id=str(row[0]),
                # The business's own published number, not a caller's.
                title=f"No calls from {row[1]} for three days",
                detail=FORWARDED_QUIET_DETAIL,
                rule=None,
                occurred_at=row[2],
                href="/phone-number?section=existing",
            )
            for row in rows
        ],
        total=_matching(rows),
    )


#: What the owner is told while caller memory waits on the updated statement (D-900).
CALLER_MEMORY_PAUSED_DETAIL = "Accept the updated statement to resume it on your agents."

_CALLER_MEMORY_PAUSED_SQL = (
    f"SELECT a.id, COALESCE(o.caller_memory_attested_at, a.updated_at), {AGENT_REF_COLUMN} "
    "FROM agents a JOIN organizations o ON o.id = a.tenant_id "
    "WHERE a.caller_memory_enabled AND a.deleted_at IS NULL AND a.archived_at IS NULL "
    f"AND NOT {MEMORY_ON_SQL} ORDER BY a.created_at, a.id LIMIT 200"
)


async def caller_memory_paused(session: AsyncSession) -> AttentionSource:
    """One item for the account while agents it switched to remember callers are paused on
    an older caller-memory statement (a LIVE state, like `low_credit`). It links to the
    first such agent's settings, where the statement is accepted once for the account. None
    where calls cannot use a memory: there is nothing to resume."""
    paused = (await session.execute(text(_CALLER_MEMORY_PAUSED_SQL))).all()
    row = next((r for r in paused if remembers_callers(engine_of_ref(r[2]))), None)
    if row is None:
        return AttentionSource(kind="caller_memory_paused", items=[], total=0)
    item = AttentionItem(
        kind="caller_memory_paused",
        id="caller-memory-paused",
        title="Caller memory is paused",
        detail=CALLER_MEMORY_PAUSED_DETAIL,
        rule=None,
        occurred_at=row[1],
        href=f"/agents/{row[0]}?section=settings#call-handling",
    )
    return AttentionSource(kind="caller_memory_paused", items=[item], total=1)


#: What the owner is told about a customer data request nearing its deadline (D-943).
RIGHTS_REQUEST_DUE_DETAIL = "A customer asked about their data. Answer it on Data rights."

#: A data request's kind (`compliance.models.RIGHTS_REQUEST_KINDS`) as the owner says it.
RIGHTS_REQUEST_WORDS: dict[str, str] = {
    "access": "request to see their data",
    "correction": "request to correct their data",
    "erasure": "request to delete their data",
    "nomination": "request to name someone for their data",
    "grievance": "complaint about their data",
}


def rights_request_title(kind: str, due_at: datetime) -> str:
    """`Answer a customer's request to delete their data by 3 Dec`, the day in IST."""
    what = RIGHTS_REQUEST_WORDS.get(kind, "request about their data")
    day = due_at.astimezone(IST)
    return f"Answer a customer's {what} by {day.day} {day:%b}"


_RIGHTS_DUE_SQL = (
    "SELECT id, kind, due_at, count(*) OVER () AS matching FROM data_rights_requests "
    "WHERE status = 'open' AND due_at <= now() + make_interval(days => :days) "
    "ORDER BY due_at, id LIMIT :limit"
)


async def rights_requests_due(
    session: AsyncSession, *, limit: int = DEFAULT_LIMIT
) -> AttentionSource:
    """Open customer data requests within `RIGHTS_REMINDER_DAYS` of their 90-day deadline,
    or past it (a LIVE state, like `forwarded_line_quiet`): answering one clears it."""
    rows = (
        await session.execute(text(_RIGHTS_DUE_SQL), {"days": RIGHTS_REMINDER_DAYS, "limit": limit})
    ).all()
    return AttentionSource(
        kind="rights_request_due",
        items=[
            AttentionItem(
                kind="rights_request_due",
                id=str(row[0]),
                title=rights_request_title(str(row[1]), row[2]),
                detail=RIGHTS_REQUEST_DUE_DETAIL,
                rule=None,
                occurred_at=row[2],
                href="/data-rights",
            )
            for row in rows
        ],
        total=_matching(rows),
    )


async def attention_queue(session: AsyncSession, *, limit: int = DEFAULT_LIMIT) -> dict[str, Any]:
    """Every source, newest first, with per-kind counts for the nav badge.

    **A count and a page are different questions, and this answers both separately.**
    `counts`/`total` are how many things EXIST; `items` is the newest `limit` of them.
    They used to be one question — each source fetched 25 rows and the counts were `len()`
    over what came back — so a client with 40 blocked leads was told 25, and the nav badge,
    the screen's "showing N of M" and the operator planning the day all inherited it. A
    number that saturates silently is worse than a missing one: nothing about a flat 25
    says "this is a floor", so it gets read as a fact and planned against.

    Counting separately from fetching is the answer THIS REPO ALREADY CHOSE for the same
    bug one screen over: `LeadListOut.status_counts_matching_search` exists because a
    tally derived from a capped page told a client "new 0, contacted 0"
    (crm/schemas.py states it). Following the precedent also keeps one way of answering
    "how many" in the CRM, which is worth more than either implementation.

    Rejected, raising the cap: 25 → 200 moves the ceiling without removing it, and the
    number underneath is still `len(page)` in a bigger hat — it fails silently again at
    the first tenant who exceeds it, which is exactly the tenant who most needs the
    queue. Rejected, publishing the saturation as an `at_least` flag: it is honest, but
    it makes every consumer of the badge — this screen, the shell's bell, whatever reads
    the API next — carry two cases forever to save one aggregate over a 14-day,
    tenant-scoped window that the row query already scans.

    **One round trip per source, not two.** The count's scope here is IDENTICAL to the
    page's (same predicate, no offset, just newest-N), so each source's query carries
    `count(*) OVER () AS matching` on every row: the window is evaluated over the whole
    result set before LIMIT truncates it, so one statement answers both. That is the
    difference from `list_leads_page`, which genuinely needs two statements because its
    counts deliberately drop the `status` filter its rows keep.

    MEASURED, on one tenant seeded with a busy fortnight — 2,000 blocked leads, 400
    failed deliveries, 400 campaigns (800 contacts), 400 rejected KB sources — over a
    warm pooled connection to local pg16, median of 9 whole-queue runs, twice:

    - the four capped queries this replaces (LIMIT 25, no counts): 21.0ms / 22.2ms
    - the four shipped here (LIMIT 50 + `count(*) OVER ()`):       22.9ms / 22.4ms
    - eight statements: each page plus its own `SELECT count(*)`:  37.5ms / 41.5ms

    So the truth costs about **+1.4ms (+7%)**, and the obvious way of buying it would
    have cost +78% — the same four predicates scanned twice plus four more round trips.
    The window count is not free in principle: it denies the planner an early-terminating
    LIMIT and materializes the matching set. It is cheap here because that set is one
    tenant's 14-day backlog and the ORDER BY already had to see all of it.

    **Each source is fetched to the MERGED limit**, not to a smaller per-source one: the
    newest `limit` rows of a merge can all come from a single source, so a source capped
    lower would make "the N most recent" false while the sentence on the screen kept
    claiming it.
    """
    sources = [
        await blocked_leads(session, limit=limit),
        await failed_deliveries(session, limit=limit),
        await stalled_campaigns(session, limit=limit),
        await knowledge_waiting(session, limit=limit),
        await inbound_stopped(session, limit=limit),
        await broken_actions(session, limit=limit),
        await hot_leads(session, limit=limit),
        await calls_needing_you(session, limit=limit),
        await failed_calls(session, limit=limit),
        await forwarded_line_quiet(session, limit=limit),
        await low_credit(session),
        await caller_memory_paused(session),
        await rights_requests_due(session, limit=limit),
    ]
    items = sorted(
        (item for source in sources for item in source.items),
        key=lambda item: item.occurred_at,
        reverse=True,
    )[:limit]
    # Kinds with nothing in them stay OUT of the map rather than answering 0 — the
    # documented contract (`AttentionOut.counts`) that the screen reads as "absent means
    # zero" when it decides which chips to draw.
    counts: dict[str, int] = {source.kind: source.total for source in sources if source.total}
    return {
        "total": sum(counts.values()),
        "counts": counts,
        "items": [
            {
                "kind": item.kind,
                "id": item.id,
                "title": item.title,
                "detail": item.detail,
                "rule": item.rule,
                "occurred_at": item.occurred_at,
                "href": item.href,
            }
            for item in items
        ],
    }


__all__ = [
    "BLOCK_REMEDIES",
    "DEFAULT_LIMIT",
    "FAILED_CALL_DAYS",
    "GOAL_REACHED_DETAIL",
    "NEEDS_YOU_DETAIL",
    "SHEET_FAILURE_REMEDIES",
    "WINDOW_DAYS",
    "AttentionItem",
    "AttentionSource",
    "attention_queue",
    "blocked_leads",
    "caller_memory_paused",
    "calls_needing_you",
    "failed_calls",
    "failed_deliveries",
    "goal_outcome_labels",
    "goal_title",
    "hot_leads",
    "knowledge_waiting",
    "low_credit",
    "rights_requests_due",
    "stalled_campaigns",
]
