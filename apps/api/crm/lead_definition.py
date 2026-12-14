"""What the product counts as a lead: the one definition every lead count and rate reads.

Every person called or calling gets a row in `leads`, so a row is a contact, a potential
lead, and not a lead. A LEAD is a person whose record reached interested, hot or won: they
showed interest. This is how an ad platform counts leads: Meta's "Leads (form)" is the form
responses people submitted, not everyone who saw the ad, and its cost per lead is spend over
those. The Leads screen keeps listing every contact by status; a COUNT or a RATE that says
"leads" comes from here, and one that means everyone says "people".

WHEN A PERSON BECAME A LEAD is the first `status_change` timeline row into the band. Both
writers of a status move write that row in the same transaction: the after-call rules
(`workers/pipeline._advance_lead_status`) and a person (`crm/service.set_lead_status`).
`status_set_at` is not the date: every later move (interested to hot, or a person's lost)
rewrites it, which would file one lead under several windows or drop it. A lead that later
fell out of the band (marked lost) still became a lead on that day, as a submitted form stays
a lead after the sale is lost, so each person is counted once, on one day, and a total of
leads is the same set with no window. A row standing in the band with no such timeline row
is dated by `status_set_at`, else `created_at`, rather than left out.

A TEST CALL NEVER MAKES A LEAD (founder, 5 Nov 2026). A test call is the owner ringing their
own agent; counting it would lower cost per lead with the owner's own enthusiasm. The
after-call rules move a lead on a test call like on any other (the timeline stays true), so
the exclusion is here, in the one definition, rather than in each reader: a move the
after-call rules made (`by = after_call_rules`) counts only when the call that caused it,
named by the move's `call_id`, was a real call. A person's own move counts whatever calls
came before it, because a person chose it. A move written before moves named their call
counts once the lead has had a real call at or before it; that rule let a test call to a
number that had once had a real call move it to Goal reached.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final, get_args

from apps.api.crm.schemas import LeadStatus

#: The statuses that make a contact a lead.
LEAD_BAND: Final[tuple[LeadStatus, ...]] = ("interested", "hot", "won")

#: The statuses of a lead that reached the business's goal: `hot` is set when a call ends on
#: an outcome the business marked as its goal (D-836, `analytics/proof.reaches_goal`) or by a
#: person, and `won` lies past it. Every "reached a goal" count reads this.
GOAL_BAND: Final[tuple[LeadStatus, ...]] = ("hot", "won")

#: What an owner reads for the `hot` stage. `hot` is the platform's internal key and a sales
#: word: a business that sells nothing (an app calling its registered users) has no "hot
#: lead", so no client-facing text says it. "Goal reached" is true for every business, and
#: the specific goal is named by the business's own outcome label wherever one call is meant.
GOAL_STAGE_NAME: Final = "Goal reached"

#: Every stage key, in ladder order. The keys are what rules, counts and filters read; a
#: business renames only what its owner and staff read (`clean_stage_labels`).
STAGE_KEYS: Final[tuple[str, ...]] = get_args(LeadStatus)
#: A stage's own name is a tab, a badge and a CSV cell: one short line.
STAGE_LABEL_MAX_CHARS: Final = 30

#: Built by joining quoted literals rather than `repr(LEAD_BAND)`: the same text, but one
#: `scripts/check_raw_sql.py` can trace to literals in this file, where `repr()` of a value
#: is text it cannot vouch for.
_BAND_SQL: Final = "(" + ", ".join(f"'{status}'" for status in LEAD_BAND) + ")"

#: Every lead of the session's account, one row each: `id`, `agent_id`, `first_call_id`,
#: `status`, `became_lead_at`. A derived table: `FROM {BECAME_LEADS_SQL} AS bl WHERE
#: bl.became_lead_at >= :start AND bl.became_lead_at < :end`. RLS on `leads` and
#: `lead_events` scopes it; the timeline read is one grouped pass over the account's
#: status moves, joined by hash rather than probed per lead.
#: A call that is not a test call: not a free-trial call and not a paid test call (D-697,
#: D-859), the same predicate `analytics/service._CALLS_IN_RANGE` leaves test calls out by.
#: Nor our own check that a forwarded number reaches the agent (D-746), which nobody made.
REAL_CALL_SQL: Final = "NOT (c.trial_call OR c.paid_test_call) AND c.forwarding_test_id IS NULL"

#: Each lead's first real call, by when it was made.
_FIRST_REAL_CALL = (
    "(SELECT c.lead_id, min(c.created_at) AS first_real_at FROM calls c "
    f"WHERE c.lead_id IS NOT NULL AND {REAL_CALL_SQL} GROUP BY c.lead_id)"
)

#: The moves in the timeline (`e`, beside `_FIRST_REAL_CALL` as `fr`) that a test call did not
#: make: a person's own, or the after-call rules' for a real call.
_REAL_MOVES = (
    "FROM lead_events e "
    f"LEFT JOIN {_FIRST_REAL_CALL} fr ON fr.lead_id = e.lead_id "
    "WHERE e.type = 'status_change' "
    "AND (e.payload ->> 'by' IS DISTINCT FROM 'after_call_rules' "
    "OR (e.payload ->> 'call_id' IS NULL AND fr.first_real_at <= e.created_at) "
    "OR EXISTS (SELECT 1 FROM calls c WHERE c.id = CAST(e.payload ->> 'call_id' AS uuid) "
    f"AND {REAL_CALL_SQL})) "
)

#: When the account first reached its goal, the owner's own test calls left out. Bind
#: `:goal` to `GOAL_BAND`.
FIRST_GOAL_SQL: Final = (
    f"SELECT min(e.created_at) {_REAL_MOVES}AND e.payload ->> 'status' = ANY(:goal)"
)

BECAME_LEADS_SQL: Final = (
    "(SELECT l.id, l.agent_id, l.first_call_id, l.status, "
    "COALESCE(r.reached_at, l.status_set_at, l.created_at) AS became_lead_at "
    "FROM leads l LEFT JOIN ("
    f"SELECT e.lead_id, min(e.created_at) AS reached_at {_REAL_MOVES}"
    f"AND e.payload ->> 'status' IN {_BAND_SQL} "
    "GROUP BY e.lead_id) r ON r.lead_id = l.id "
    # A row standing in the band with no timeline move into it (written before the timeline
    # existed) still counts; one whose only moves in were test calls' does not.
    "WHERE l.deleted_at IS NULL AND (r.reached_at IS NOT NULL OR ("
    f"l.status IN {_BAND_SQL} AND NOT EXISTS (SELECT 1 FROM lead_events t "
    f"WHERE t.lead_id = l.id AND t.type = 'status_change' "
    f"AND t.payload ->> 'status' IN {_BAND_SQL}))))"
)

__all__ = [
    "BECAME_LEADS_SQL",
    "FIRST_GOAL_SQL",
    "GOAL_BAND",
    "GOAL_STAGE_NAME",
    "LEAD_BAND",
    "REAL_CALL_SQL",
    "STAGE_KEYS",
    "STAGE_LABEL_MAX_CHARS",
    "clean_stage_labels",
    "default_stage_name",
    "goal_reached_words",
    "stage_name",
]


def default_stage_name(status: str) -> str:
    """The platform's name for a stage: its word capitalised, `hot` as `GOAL_STAGE_NAME`."""
    return GOAL_STAGE_NAME if status == "hot" else status.replace("_", " ").capitalize()


def clean_stage_labels(labels: Mapping[str, object] | None) -> dict[str, str]:
    """A business's own stage names, keyed by stage, as stored and served. Unknown keys,
    blanks and a name equal to the platform's are dropped (no override); each name is one
    line cut to `STAGE_LABEL_MAX_CHARS`; a name another stage already reads by keeps the
    platform's, so two tabs never read the same. The web's `stageLabel` reads the result."""
    defaults = {key: default_stage_name(key) for key in STAGE_KEYS}
    out: dict[str, str] = {}
    taken: set[str] = set()
    for key in STAGE_KEYS:
        raw = (labels or {}).get(key)
        if not isinstance(raw, str):
            continue
        label = " ".join(raw.split())[:STAGE_LABEL_MAX_CHARS].strip()
        if not label or label == defaults[key]:
            continue
        folded = label.casefold()
        clashes = {name.casefold() for other, name in defaults.items() if other != key}
        if folded in clashes or folded in taken:
            continue
        taken.add(folded)
        out[key] = label
    return out


def stage_name(status: str, labels: Mapping[str, str] | None = None) -> str:
    """A stage as this business reads it: its own name when it has one (`labels`, from
    `crm.stage_labels.stage_labels`), else the platform's. The web's `stageLabel` spells the
    same mapping for the screens."""
    named = (labels or {}).get(status)
    return named or default_stage_name(status)


def goal_reached_words(labels: Mapping[str, str] | None = None) -> str:
    """What "reached the goal" says after a count or a name: "reached a goal" while the
    business has not named its goal stage, else "at App installed"."""
    named = (labels or {}).get("hot")
    return f"at {named}" if named else "reached a goal"
