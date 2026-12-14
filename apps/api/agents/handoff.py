"""THE HUNT LIST: who takes a call the agent hands over, and who is on duty right now.

D-533. The founder's question was "if the call is to be forwarded to a real human then how
is it handled, and to which number?" — with four decisions: one ordered hunt list rather
than departments, a spoken whisper to the human before bridging, try the next number then
fall back to a call-back, and never transfer outside business hours.

**WHICH OF THOSE FOUR EACH ENGINE CAN KEEP.** The evidence is in
`calevate_shared.engine.HandoffSpec` and `docs/evidence/handoff-warm-transfer.md`; the summary a
reader of THIS file needs:

* **The whisper needs the caller's telephony leg, so only our own loop can give it.** Playing
  words to the called party before bridging is a carrier feature, and on our own loop we hold the
  carrier account (`engine/carriers.PlivoCarrier`). On Plivo a business an operator names in
  `warm_hand_over_tenant_ids` gets it (`engine/plivo_mpc`): the person hears who is calling and
  the agent's reason (`whisper_words`) and presses a key to take the call. It stays off by
  default until a real call proves it. On Bolna, which places the leg on the account connected to
  IT, it is still not achievable: there the person gets a plain transfer.
* **In-call failover down the list is not achievable on Bolna.** That engine latches after the
  first handover and answers every later attempt with "Call transfer already in progress"
  (VERIFIED-OSS: `bolna-ai/bolna@cd2e192`, `bolna/agent_manager/task_manager.py:3116-3126`,
  read 4 Sep 2026), so publishing one tool per member would produce an agent that silently
  tries exactly one of them. On our own loop a caller nobody picked up for comes back to the
  agent, which may put them through again (`hand_over_tries`).

**SO THE HUNT LIST IS RESOLVED BEFORE THE CALL RATHER THAN DURING IT**, and that is the
one honest reading of "tried in turn" this platform supports: `on_duty` walks the roster in
order and returns the FIRST member who is active and within their hours, that number is
published as the agent's single handoff destination, and a handover that reaches nobody
becomes a call-back in the queue that already exists (`callbacks/service.py`). The order is
still the product — position 0 is who normally answers — it is just honoured by choosing
rather than by ringing.

**DECISION 4 IS ENFORCED BY ABSENCE, WHICH IS THE ONLY PLACE IT CAN BE ENFORCED.** The
destination is fixed when the agent is published and no instruction reaches a running call,
so "do not transfer after 9pm" written into a prompt is a request to a model. Outside every
member's hours `on_duty` returns a verdict with no member, `publish_agent` sends
`handoff=None`, the adapter emits no transfer tool at all, and the model has nothing to
fire. Nobody's personal mobile can ring at 11pm because the agent does not know the number.

**UNKNOWN HOURS MEAN NOBODY IS ON DUTY, and that is deliberate.** `is_after_hours` is
tri-valued and its third answer is "we do not know" — an agent with no `business_hours`
recorded, or a day nobody filled in. FLOWS §3's default for the AGENT is 24/7, and this
takes the opposite default for the same reason it takes any default at all: the thing at
stake is not whether an AI answers the phone at 3am, it is whether a named person's private
mobile rings. The client is told exactly this, with the fix ("record your opening hours"),
rather than being left with a feature that is quietly off.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final
from uuid import UUID

from calevate_shared import spoken_lines
from calevate_shared.engine import E164, HandoffSpec
from calevate_shared.languages import get_language
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.business_hours import is_after_hours
from apps.api.agents.live_apply import queue_live_apply
from apps.api.agents.models import is_published
from apps.api.agents.transfer_providers import PLATFORM_CANNOT_TRANSFER, transfer_blocked_reason
from apps.api.core.errors import ProblemError
from apps.api.db.base import uuid7
from apps.api.db.ownership import assert_visible
from apps.api.db.result import rowcount_of
from apps.api.engine import get_engine
from apps.api.forwarding.service import assert_not_forwarded
from apps.workers.redaction import redact

#: What the live apply a saved list queues is recorded as.
LIVE_APPLY_REASON: Final = "hand_over"

#: How many people one agent may hand a call to. A BOUNDED LIST for the reason every
#: bounded list in this repo exists: the roster is rewritten wholesale on every edit, it is
#: read on every publish, and a client pasting a contact export must be refused at the
#: boundary rather than turning one publish into a thousand-row scan. Ten is the business
#: profile's limit on contacts (`tenancy/business_profile.MAX_CONTACTS`),
#: kept identical so the two screens cannot disagree about what a roster is.
MAX_HANDOFF_MEMBERS: Final = 10

#: What the agent must tell a caller when our hand-over action places no leg. One producer:
#: this sentence is the difference between an honest refusal and a caller left on hold, and
#: a second copy is a second chance to soften it into a promise. It forbids "transferring
#: you now" and "please hold" because both are true only of a leg that was placed.
HANDOFF_DEGRADED_SAY: Final = (
    "You CANNOT put this caller through to a person on this line, and you must not say you "
    "are transferring them or ask them to hold. Tell them plainly that you are not able to "
    "connect them right now, apologise, and offer either to have somebody call them back — "
    "then use the call-back tool if they agree — or to take a message."
)

#: What the agent is told when nobody picked up and the caller is back with it. Its own words,
#: in the caller's language, and nothing already said is said again: the notices of an opening
#: belong to the start of a call and this is the middle of one.
HANDOFF_CAME_BACK_SAY: Final = (
    "You put this caller through and nobody picked up. They are back on the line with you now "
    "and have heard nothing but ringing. In one short sentence of your own, say that nobody is "
    "free to take the call right now. Then ask whether they would like to be called back or to "
    "leave a message, and use the call-back tool if they agree. Do not greet them again, do not "
    "introduce yourself again and do not repeat what was said before. Then carry on with the call."
)

#: The longest the agent's reason may be in the whisper, after redaction: the person listens to
#: it while their phone is in their hand, and the phone company reads it out at its own pace.
MAX_WHISPER_REASON_CHARS: Final = 300


def whisper_words(*, name: str, reason: str, accept_key: str) -> str:
    """What the person hears before taking a warm hand-over: the founder's English lines
    (`spoken_lines.json`, entries `whisper` and `whisper.caller`) around the caller's name, when
    our records know it, and the agent's reason. English because the phone company's voice that
    speaks it has no Indian language. The reason is redacted: it is what the caller said."""
    about = ""
    if name.strip():
        about = spoken_lines.lines("whisper.caller")[_FALLBACK_LANGUAGE].format(name=name.strip())
    why = (redacted_brief(reason) or "")[:MAX_WHISPER_REASON_CHARS].strip()
    if why:
        about += why if why.endswith((".", "?", "!")) else f"{why}."
        about += " "
    return spoken_lines.lines("whisper")[_FALLBACK_LANGUAGE].format(about=about, key=accept_key)


#: What a client is told when a handover number is outside India, beside the field.
HANDOFF_NUMBER_NOT_INDIA: Final = (
    "Calevate can only put callers through to Indian numbers. Enter this person's mobile "
    "number starting with +91."
)

#: What a client is told when a number they would pass callers to is a 140-series one.
HANDOFF_NUMBER_PROMOTIONAL: Final = (
    "Calls cannot be passed to a 140-series number, which is kept for promotional calls. "
    "Enter this person's own mobile or landline number."
)


def india_handoff_number(value: str) -> str:
    """Pydantic after-validator for every number callers may be passed or forwarded to.

    The India-only freeze (`compliance.service.INDIA_E164_PREFIX`) is refused when the
    number is registered, so the roster never holds a number the platform will not ring
    and the client is told while they are looking at the form rather than by a caller who
    was never put through. The business profile's contacts
    (`tenancy/business_profile.BusinessContactIn`), the one place a roster number is typed,
    and the healer's forwarding phone (`healer/routes.FallbackPhoneIn`) validate through
    this function.

    A 140-series number (`agents.models.series_for_e164`) is refused too: promotional
    calling is dropped (founder decision, 18 Oct 2026), so no caller is handed to one.

    Imported inside the function because `compliance.service` imports `agents.service`,
    which imports this module.
    """
    from apps.api.agents.models import series_for_e164
    from apps.api.compliance.service import INDIA_E164_PREFIX

    if not value.startswith(INDIA_E164_PREFIX):
        raise ValueError(HANDOFF_NUMBER_NOT_INDIA)
    if series_for_e164(value) == "140":
        raise ValueError(HANDOFF_NUMBER_PROMOTIONAL)
    return value


#: The longest a handover `reason` or `summary` may be after redaction. Both are written
#: by a language model with no length contract and land in a column a client reads, so an
#: unbounded model output would be an unbounded row (`callbacks.MAX_NOTE`'s reason).
MAX_BRIEF_CHARS: Final = 600


def redacted_brief(raw: object) -> str | None:
    """The model's words about a live conversation, redacted and bounded, or None.

    The one producer of `handoff_attempts.reason` / `summary`, written by the engine's
    hand-over job (`workers/handoff`). The prose can carry anything the caller said out
    loud (a card number, an Aadhaar, a second phone number), and SEC-COMP §4's
    `text_redacted` rule applies to the column exactly as to a transcript.
    """
    if not isinstance(raw, str):
        return None
    cleaned = redact(raw.strip()).text.strip()
    return cleaned[:MAX_BRIEF_CHARS] or None


#: WHEN the agent should hand over, when the client has written nothing of their own.
#:
#: The LLM reads this to decide, so it names the caller's own words rather than a category
#: — the vendor's guidance is that a vague description is an unreliable trigger
#: (VERIFIED-VENDOR-DOCS: `bolna-findings/mirror/pages/tool-calling/transfer-calls.md`,
#: "Be Specific"). It deliberately does NOT say "transfer if you cannot answer": that turns
#: every gap in the knowledge base into somebody's phone ringing.
HANDOFF_TRIGGER_DEFAULT: Final = (
    "Hand the call to a person when the caller asks to speak to a human, a manager or the "
    "owner, when they are upset or say they have already tried to resolve this, or when "
    "they raise something about money, a complaint or safety that you have not been given "
    "an answer for. Do not hand over merely because you do not know something."
)

#: The language every template table here falls back to. English rather than Telugu for
#: `compliance/disclosure.DEFAULT_LANGUAGE`'s stated reason: a template rendered in a
#: language the business does not speak is worse than one in the lingua franca.
#:
#: ⚠ **IT IS NO LONGER A HAND-TYPED TAG, AND THE REASON IT WAS ONE STILL HOLDS FOR THE
#: MODULE IT NAMED.** This used to re-spell `disclosure.DEFAULT_LANGUAGE` because importing
#: `compliance/disclosure` from here closes a real cycle (`agents/service` → this →
#: `compliance/disclosure` → `compliance/optout` → `compliance/service` → `agents/service`)
#: that `import apps.api.main` refuses outright. That argument was about THAT module, not
#: about the string: `calevate_shared` imports no app code at all (the first import-linter
#: contract), so taking the tag from the declaration closes nothing. The two constants now
#: agree because they read one row, not because two comments say they should.
_FALLBACK_LANGUAGE: Final = get_language("english_india").bcp47


#: WHAT THE CALLER HEARS while the handover is placed, per language: the founder's lines
#: (`calevate_shared/spoken_lines.json`, entry `handover`), never typed here (G4-1).
#:
#: Composed by the platform rather than typed by a client, for `compliance/disclosure.py`'s
#: reason: this sentence is spoken on every escalated call and the wording is a product
#: decision, not a per-agent field. It promises only what every engine can keep — that
#: somebody is being rung — and never "they know why you are calling", which only the warm
#: hand-over keeps.
def handover_lines() -> dict[str, str]:
    """Read where it is said: the founder writes over it on Ops > Call lines."""
    return spoken_lines.lines("handover")


#: Why nobody is on duty. Each value is a sentence a CLIENT is shown and an operator
#: metric label, so the set is closed and each member has an authored remediation below.
_UNAVAILABLE_REASONS: Final[dict[str, str]] = {
    "disabled": "Transfer to a person is off for this agent. Turn it on to use it.",
    "no_members": "Nobody is chosen to take calls. Add someone from your team.",
    "none_active": (
        "Everyone on the list is switched off. Switch someone back on, or callers get a call-back."
    ),
    "hours_unknown": (
        "Add your opening hours so we know when to ring your team. Until then, nobody is rung."
    ),
    "outside_hours": "Nobody is available right now, so callers get a call-back.",
    PLATFORM_CANNOT_TRANSFER: (
        "Transfers are not available yet. Callers who ask for a person are told so and "
        "get a call-back. Nothing to change here."
    ),
}


@dataclass(frozen=True)
class RosterMember:
    """One row of the roster, as every reader here uses it."""

    id: UUID
    position: int
    label: str
    #: PII (hard rule 6). Nothing in this module logs it.
    phone_e164: E164
    hours: dict[str, Any] | None
    active: bool
    note: str | None
    #: The business contact this rung is (D-695). Defaulted for rows built in tests.
    contact_id: UUID | None = None


@dataclass(frozen=True)
class OnDuty:
    """WHO would take a call handed over at this instant, and if nobody, why not.

    A VERDICT RATHER THAN AN `Optional[RosterMember]`, and the reason is the screen. "No
    handover destination" has five distinct causes and four of them are things the client
    can fix in under a minute; returning None would collapse them into one silence and
    leave a client with a feature that does not work and no sentence explaining it. It is
    the shape `DispatchDecision` already uses for the same problem on the dial path.
    """

    member: RosterMember | None
    #: `None` when a member was found; otherwise a key of `_UNAVAILABLE_REASONS`.
    reason: str | None

    @property
    def remediation(self) -> str | None:
        """What the client should do about it, in one sentence they can act on."""
        return None if self.reason is None else _UNAVAILABLE_REASONS[self.reason]


_ROSTER_SQL = (
    "SELECT id, position, label, phone_e164, hours, active, note, contact_id "
    "FROM agent_handoff_members WHERE agent_id = :aid ORDER BY position"
)


async def roster(session: AsyncSession, *, agent_id: UUID) -> list[RosterMember]:
    """This agent's roster, in order. RLS scopes it — a wrong id is zero rows.

    No `WHERE tenant_id` and that is not an omission: the policy matches on `tenant_id`
    and a second, weaker expression of the same isolation is what `agents/assist_leg.py`
    argues against at length.
    """
    rows = (await session.execute(text(_ROSTER_SQL), {"aid": agent_id})).all()
    return [
        RosterMember(
            id=row[0],
            position=row[1],
            label=row[2],
            phone_e164=row[3],
            hours=row[4],
            active=row[5],
            note=row[6],
            contact_id=row[7],
        )
        for row in rows
    ]


def resolve_on_duty(
    members: list[RosterMember],
    *,
    enabled: bool,
    agent_hours: dict[str, Any] | None,
    at: datetime,
) -> OnDuty:
    """The first member who can be rung at `at`, or the reason nobody can.

    PURE, and taking the roster as a value rather than a session, so the rule is testable
    against a clock instead of against a database and so the publish path and the client's
    screen cannot reach two different answers from the same rows.

    A member with their OWN `hours` is judged on those; one with none inherits the agent's.
    Inheriting is what a three-person shop wants — the roster is "who is around when we are
    open" — and per-member hours are what a rota needs.

    ORDERED, ALWAYS, AND THE ORDER IS THE ONLY FAILOVER THIS ENGINE ALLOWS. Position 0 is
    who normally answers; a later position is reached because the earlier ones are off
    duty or switched off, never because an earlier one did not pick up (see the module
    docstring).
    """
    if not enabled:
        return OnDuty(member=None, reason="disabled")
    if not members:
        return OnDuty(member=None, reason="no_members")
    active = [m for m in members if m.active]
    if not active:
        return OnDuty(member=None, reason="none_active")
    # `unknown` is tracked separately from `outside` so the client is told which of the two
    # they are in: one is fixed by recording opening hours, the other by waiting until
    # morning, and a single "nobody is available" sentence would send half of them looking
    # in the wrong place.
    saw_unknown = False
    for member in active:
        verdict = is_after_hours(member.hours if member.hours else agent_hours, at)
        if verdict is False:
            return OnDuty(member=member, reason=None)
        if verdict is None:
            saw_unknown = True
    return OnDuty(member=None, reason="hours_unknown" if saw_unknown else "outside_hours")


async def on_duty(
    session: AsyncSession,
    *,
    agent_id: UUID,
    enabled: bool,
    agent_hours: dict[str, Any] | None,
    at: datetime | None = None,
) -> OnDuty:
    """`resolve_on_duty` over this agent's stored roster. THE one entry point for a publish.

    `at` defaults to now in UTC — aware, because `is_after_hours` refuses a naive instant
    rather than guessing between two timezones 5h30m apart.
    """
    members = await roster(session, agent_id=agent_id)
    return resolve_on_duty(
        members, enabled=enabled, agent_hours=agent_hours, at=at or datetime.now(UTC)
    )


def shift_changed(
    members: list[RosterMember],
    *,
    enabled: bool,
    agent_hours: dict[str, Any] | None,
    at: datetime,
    within: timedelta,
) -> bool:
    """Did who takes the calls change by the clock alone in the `within` before `at`? Asked
    minute by minute, the smallest step opening hours are written in."""
    now = resolve_on_duty(members, enabled=enabled, agent_hours=agent_hours, at=at).member
    return any(
        resolve_on_duty(
            members, enabled=enabled, agent_hours=agent_hours, at=at - timedelta(minutes=back)
        ).member
        != now
        for back in range(1, int(within.total_seconds() // 60) + 1)
    )


async def spec_for(
    session: AsyncSession, agent: dict[str, Any], *, at: datetime | None = None
) -> tuple[HandoffSpec | None, OnDuty]:
    """THE one resolver every publish path uses: `(what to publish, why)`.

    Returns the verdict alongside the spec deliberately. Three callers need this — the
    publish, the experiment-arm publish, and the drift comparison — and each of them
    would otherwise re-derive "so who is on duty" from the spec, which cannot answer it:
    `None` means five different things and only the verdict tells them apart.

    **THE DRIFT PATH IS WHY THIS IS SHARED RATHER THAN INLINED IN `publish_agent`.** The
    half-hourly sweep compares what the engine holds against what a publish RIGHT NOW
    would send; if it built the destination any other way, a sweep run at 9pm would score
    an agent published at 3pm as drifted for the entirely correct reason that the roster
    has gone off duty. It is the same rule at both ends or it is a false alarm generator.

    `agent` is an `agents/service.AgentRow`, spelled loosely here for the reason
    `business_hours.py` duplicates `DAYS`: this module is on the read side of the publish
    and importing `agents/service` would close an import cycle through the opt-out chain
    (`assist_leg.py` documents the same loop).
    """
    # THE PLATFORM IS ASKED BEFORE THE ROSTER, and it decides on its own.
    #
    # An engine that cannot hand a caller over in-call has no destination to be given, and
    # publishing one would put a number on a platform that cannot dial it. It is answered as
    # a VERDICT
    # with its own reason rather than by refusing the publish: see
    # `transfer_providers.transfer_blocked_reason` for why the refusal moved.
    blocked = transfer_blocked_reason(get_engine())
    if blocked is not None:
        return None, OnDuty(member=None, reason=blocked)
    duty = await on_duty(
        session,
        agent_id=agent["id"],
        enabled=bool(agent["handoff_enabled"]),
        agent_hours=agent["business_hours"],
        at=at,
    )
    spec = handoff_spec(
        duty,
        trigger=agent["handoff_trigger"],
        language=str(agent["language_primary"]),
    )
    return spec, duty


def spoken_line_for(language: str) -> str:
    """What the caller hears while the handover is placed, in `language`.

    ONE PRODUCER, so the sentence the client's screen SHOWS and the sentence the engine
    SPEAKS cannot come to differ — `compose_opening_line` is the same discipline about the
    same class of string.

    A language with no line in its own letters gets the English line: the line only says a
    person is being rung, so English is safe, while a Telugu sentence in Latin letters is read
    by the voice as English anyway, and wrongly (D-745).
    """
    said = handover_lines()
    line = said.get(language)
    if line and spoken_lines.in_own_script(line, language):
        return line
    return said[_FALLBACK_LANGUAGE]


def handoff_spec(duty: OnDuty, *, trigger: str | None, language: str) -> HandoffSpec | None:
    """The publish-time value, or None when nobody is on duty.

    None is the whole of decision 4's enforcement: the adapter emits no transfer tool for
    it, so the model has no tool to fire (see the module docstring). Every caller passes
    this straight into `AgentConfig.handoff`; nothing else constructs a `HandoffSpec`.
    """
    if duty.member is None:
        return None
    return HandoffSpec(
        destination_e164=duty.member.phone_e164,
        trigger=(trigger or "").strip() or HANDOFF_TRIGGER_DEFAULT,
        spoken_line=spoken_line_for(language),
    )


@dataclass(frozen=True, slots=True)
class HandoffMemberWrite:
    """One rung of a roster write: a business contact and whether and when this agent may
    put a caller through to them. `hours` is the stored JSON shape (`{day: {opens, closes}
    | None}`), or None for "whenever the business is open"."""

    contact_id: UUID
    active: bool = True
    hours: dict[str, Any] | None = None
    note: str | None = None


async def replace_handoff(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    agent_id: UUID,
    enabled: bool,
    trigger: str | None,
    members: list[HandoffMemberWrite],
) -> None:
    """Replace one agent's whole handover configuration, in the order given, and queue the
    agent's live apply: the write behind `PUT /v1/agents/{id}/handoff` and Pip's
    `agent_handover_set`.

    DELETE-THEN-INSERT INSIDE ONE TRANSACTION: an upsert keyed on position would have to
    reconcile removals anyway, and a diff keyed on the member id would let two people be
    renumbered into one position halfway through. Member ids are therefore not stable across
    a write; `handoff_attempts.member_id` is `SET NULL` so a call's history survives a
    re-order, and the number that rang is copied onto the attempt row.

    Refused rather than normalised: the same contact twice (the second rung could never be
    tried) and handovers switched on with nobody listed. The numbers are never logged.
    """
    await assert_visible(session, "agent", agent_id)
    # Two saves at once (a double click, two tabs) would each delete only the rows they can
    # see and then collide on the position and contact unique indexes as a 500. Taking the
    # agent row first runs them one after the other; the second replaces the first.
    await session.execute(
        text("SELECT 1 FROM agents WHERE id = :aid AND deleted_at IS NULL FOR UPDATE"),
        {"aid": agent_id},
    )
    chosen = [m.contact_id for m in members]
    if len(set(chosen)) != len(chosen):
        raise ProblemError.business_rule(
            "handoff_duplicate_contact",
            "The same person appears more than once on this handover list.",
            remediation="List each person once. A second listing would never be tried.",
        )
    if enabled and not members:
        raise ProblemError.business_rule(
            "handoff_no_members",
            "Handing calls to a person is switched on, but nobody is on the list.",
            remediation=(
                "Add at least one person who can take a call, or switch handovers off — "
                "callers asking for a person are offered a call-back instead."
            ),
        )
    # A person whose phone forwards to the Calevate number would hand the caller straight
    # back to the agent (D-746).
    if chosen:
        phones = (
            await session.execute(
                text("SELECT phone_e164 FROM business_contacts WHERE id = ANY(:ids)"),
                {"ids": chosen},
            )
        ).scalars()
        await assert_not_forwarded(session, [str(phone) for phone in phones])
    await session.execute(
        text("DELETE FROM agent_handoff_members WHERE agent_id = :aid"), {"aid": agent_id}
    )
    for position, member in enumerate(members):
        # The name and number are copied from the contact: an id that is not one of THIS
        # client's contacts inserts nothing, under RLS, and is refused.
        inserted = await session.execute(
            text(
                "INSERT INTO agent_handoff_members (id, tenant_id, agent_id, contact_id, "
                "position, label, phone_e164, hours, active, note) "
                "SELECT :id, c.tenant_id, :aid, c.id, :pos, c.label, c.phone_e164, "
                "CAST(:hours AS jsonb), :active, :note "
                "FROM business_contacts c WHERE c.id = :cid AND c.tenant_id = :tid"
            ),
            {
                "id": uuid7(),
                "tid": tenant_id,
                "aid": agent_id,
                "cid": member.contact_id,
                "pos": position,
                "hours": json.dumps(member.hours) if member.hours else None,
                "active": member.active,
                "note": member.note,
            },
        )
        if rowcount_of(inserted) == 0:
            raise ProblemError.not_found("Contact")
    status = (
        await session.execute(
            text(
                "UPDATE agents SET handoff_enabled = :en, handoff_trigger = :trigger, "
                "updated_at = now() WHERE id = :aid AND deleted_at IS NULL RETURNING status"
            ),
            {"en": enabled, "trigger": (trigger or "").strip() or None, "aid": agent_id},
        )
    ).scalar_one_or_none()
    if is_published(status):
        # Our own loop asks who is on duty on every call; an engine whose destination is fixed
        # at publish went on ringing the person just taken off the list.
        await queue_live_apply(
            session,
            scope="agent",
            tenant_id=tenant_id,
            agent_id=agent_id,
            reason=LIVE_APPLY_REASON,
        )


__all__ = [
    "HANDOFF_CAME_BACK_SAY",
    "HANDOFF_DEGRADED_SAY",
    "HANDOFF_NUMBER_NOT_INDIA",
    "HANDOFF_NUMBER_PROMOTIONAL",
    "HANDOFF_TRIGGER_DEFAULT",
    "MAX_BRIEF_CHARS",
    "MAX_HANDOFF_MEMBERS",
    "MAX_WHISPER_REASON_CHARS",
    "HandoffMemberWrite",
    "OnDuty",
    "RosterMember",
    "handoff_spec",
    "india_handoff_number",
    "on_duty",
    "redacted_brief",
    "replace_handoff",
    "resolve_on_duty",
    "roster",
    "shift_changed",
    "spec_for",
    "spoken_line_for",
    "whisper_words",
]
