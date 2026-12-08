"""THE registry of what the healer may do without a person (D-701).

Every automatic repair on this platform is a row here: what wakes it, what it does, how it
proves the repair worked, how often it may try, what undoes it, and how far a mistake
could reach. The seven repair sweeps that each ran on their own clock are rows too
(`job`), so there is one place that answers "what fixes itself", one kill switch per row
(`Settings.healer_paused_playbooks`) and one global (`Settings.healer_enabled`), and one
ledger (`heal_actions`) of everything any of them did.

Behaviour has THREE automatic playbooks. `voice_fallback` (D-987, amending D-701's "voice
changes are only proposed") moves an agent off a voice callers cannot hear to its last
working voice and back, with the owner told and free to choose another. `call_mistake_fix`
(D-985, amending D-701 clause 6):
a mistake on real calls that a line of the agent's own script causes is fixed in those
lines, checked by the same script check, put live, watched and put back automatically if it
does not hold, with the owner told and able to undo it. `speech_habit_fix` (D-1089) writes
a habit the agent's own calls show and no script line causes (the same opening words, a
line said twice, a textbook word) into its call rules as one block, watches the next calls
and puts the block before it back if they do not improve. Everything else that changes how
an agent behaves — its model, knowledge, its disclosure lines and notices, any other
script change — stays a proposal (`healer/proposals.py`) a person approves. The model is the
narrow, pre-approved, verified, reversible actions AI-SRE tools automate (Datadog Bits AI,
Rootly), not a general fixer; no voice-AI vendor sells true self-healing.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Final, Literal

from apps.api.core.settings import get_settings

#: How far a wrong action could reach: one agent's line, one client, or every client.
BlastRadius = Literal["agent", "tenant", "platform"]

#: The playbook for the charge alarms: it pages and waits for a person (`healer/money.py`).
MONEY_REVIEW: Final = "money_review"
#: Raised by the health score (`healer/health.py`), never by a single call: an agent whose
#: score sat below its own baseline for `SUSTAINED_WINDOWS` windows.
AGENT_HEALTH_DEGRADED: Final = "agent_health_degraded"
#: Most of an agent's recent real calls failed or ended inside ten seconds.
AGENT_LINE_BROKEN: Final = "agent_line_broken"
#: Engine failures across the fleet, or broken lines at several clients at once.
ENGINE_PLATFORM_OUTAGE: Final = "engine_platform_outage"
#: An operator posted a problem on the public status page by hand (`routes.post_status`).
STATUS_POST: Final = "status_post"
#: A real call showed a mistake kind (`agents/call_mistakes`); opened by the pipeline per
#: agent and kind (`agents/mistake_fixes.open_fixes`), never from the alarm episode.
CALL_MISTAKE_SEEN: Final = "call_mistake_seen"
#: The playbook that fixes such a mistake in its line's or campaign's script (D-985, D-1005).
CALL_MISTAKE_FIX: Final = "call_mistake_fix"
#: The playbook that fixes an agent's speech habits in its call rules (D-1089).
SPEECH_HABIT_FIX: Final = "speech_habit_fix"
#: The playbook that moves an agent off a voice callers cannot hear (D-987), and the two
#: codes the pipeline and the call-problem intake open it with, never from an alarm episode.
VOICE_FALLBACK: Final = "voice_fallback"
AGENT_VOICE_FAILED: Final = "agent_voice_failed"
AGENT_SILENT_CALL: Final = "agent_silent_call"
#: The same caller ringing again after short or silent calls (D-987): a line check.
AGENT_REPEAT_HANGUPS: Final = "agent_repeat_hangups"
#: Failures callers heard on several agents of one voice or voice provider (D-987).
VOICE_DOMAIN_OUTAGE: Final = "voice_domain_outage"
VOICE_DOMAIN_FAILING: Final = "voice_domain_failing"


@dataclass(frozen=True, slots=True)
class Playbook:
    key: str
    #: Operator wording for the healer page.
    title: str
    #: Alarm codes that open an incident for this playbook.
    triggers: tuple[str, ...]
    #: What it does, how it proves it worked, and what undoes it, in operator words.
    action: str
    verify: str
    undo: str
    max_attempts: int
    cooldown_s: int
    blast_radius: BlastRadius
    #: The repair sweep this playbook runs on its schedule (`workers/settings.CRON_JOBS`).
    job: str | None = None
    #: False for a playbook that only opens an incident and pages: money is never moved
    #: by the healer.
    automatic: bool = True
    #: False when the playbook also enforces a hard rule, so no switch may stop it.
    pausable: bool = True
    #: The day the playbook first shipped: it only records what it would do for
    #: `healer_new_playbook_shadow_days` after it (D-987). None for the ones before that.
    introduced: date | None = None


PLAYBOOKS: Final[tuple[Playbook, ...]] = (
    # ---- the seven repair sweeps, absorbed -----------------------------------------
    Playbook(
        key="engine_drift",
        title="Agent settings check",
        triggers=(),
        action="Read every live agent back from the voice platform; put our settings, "
        "in-call actions and voice key back where they moved.",
        verify="The next read-back of the same agent matches.",
        undo="None needed: it writes only values our own records decide.",
        max_attempts=4,
        cooldown_s=30 * 60,
        blast_radius="agent",
        job="sweep_engine_drift",
        # The same read-back is what silences an agent proven to have lost its
        # truthful-answer rule (hard rule 5), so neither kill switch may stop it.
        pausable=False,
    ),
    Playbook(
        key="engine_webhooks",
        title="Call updates from the voice platform",
        triggers=("engine_webhook_redelivery_failed", "engine_webhook_sweep_incomplete"),
        action="Re-register, re-enable or resubscribe each agent's call-event endpoint and "
        "ask the platform to redeliver the last seven days.",
        verify="The alarm that woke it has not recurred since the repair.",
        undo="None needed: the endpoint is ours.",
        max_attempts=3,
        cooldown_s=20 * 60,
        blast_radius="platform",
        job="reconcile_engine_webhooks",
    ),
    Playbook(
        key="workspace_retry",
        title="Client workspace setup",
        triggers=("engine_workspace_provisioning_failed",),
        action="Queue the client's voice-platform workspace again.",
        verify="The client's workspace is active.",
        undo="None needed: a workspace is created once and reused.",
        max_attempts=3,
        cooldown_s=60 * 60,
        blast_radius="tenant",
        job="retry_engine_workspaces",
    ),
    Playbook(
        key="workspace_sweep",
        title="Client workspace upkeep",
        triggers=(),
        action="Resubmit expired business details, check each workspace inherits our voice "
        "key, forget clones the platform no longer holds.",
        verify="The sweep finished its walk.",
        undo="None needed.",
        max_attempts=1,
        cooldown_s=24 * 60 * 60,
        blast_radius="tenant",
        job="sweep_engine_workspaces",
    ),
    Playbook(
        key="kb_drift",
        title="Agent knowledge check",
        triggers=(),
        action="Compare each agent's knowledge on the platform with ours and record drift.",
        verify="The sweep finished its batch.",
        undo="None needed: it records only.",
        max_attempts=1,
        cooldown_s=60 * 60,
        blast_radius="agent",
        job="sweep_kb_drift",
    ),
    Playbook(
        key="number_reconcile",
        title="Phone number check",
        triggers=(),
        action="Put each number's agent back where the platform moved it; alarm on numbers "
        "rented but unrecorded.",
        verify="The sweep finished its walk.",
        undo="None needed: the attachment our records name is the right one.",
        max_attempts=1,
        cooldown_s=24 * 60 * 60,
        blast_radius="tenant",
        job="reconcile_engine_numbers",
    ),
    Playbook(
        key="charge_reconcile",
        title="Call charge comparison",
        triggers=(),
        action="Compare what the platform charged per call with what we metered.",
        verify="The sweep finished its walk.",
        undo="None needed: it records only.",
        max_attempts=1,
        cooldown_s=60 * 60,
        blast_radius="platform",
        job="reconcile_engine_charges",
    ),
    # ---- woken by an alarm ------------------------------------------------------------
    Playbook(
        key="outbox_replay",
        title="Failed background jobs",
        triggers=("outbox_dead_letter",),
        action="Put each job's dead letters back on the queue, one job at a time.",
        verify="That job's dead-letter count is back to zero.",
        undo="None needed: every queued job is idempotent on its key.",
        max_attempts=2,
        cooldown_s=30 * 60,
        blast_radius="platform",
    ),
    Playbook(
        key="agent_repair",
        title="Agent repair",
        triggers=(AGENT_HEALTH_DEGRADED,),
        action="Re-check and repair one agent's settings, call-event endpoint and in-call "
        "actions; propose a fix to the client when the cause is the agent's own behaviour.",
        verify="The agent's next scored windows are back within its baseline.",
        undo="None needed: it writes only values our own records decide.",
        max_attempts=2,
        cooldown_s=30 * 60,
        blast_radius="agent",
    ),
    Playbook(
        key=CALL_MISTAKE_FIX,
        title="Fix a mistake on real calls in its line's or campaign's script",
        triggers=(CALL_MISTAKE_SEEN,),
        action="Find the lines of the script of the Inbound line or campaign the call was on "
        "that cause the mistake, and have Pip rewrite them as a draft there for the owner "
        "(billed to the client's AI allowance); wait while a draft is already open or the "
        "allowance is used up. A call on neither has no script to fix.",
        verify="The draft is written and changes the named lines; the owner keeps or "
        "discards it on the line's or campaign's page.",
        undo="None needed: nothing reaches a caller until the owner keeps the draft and puts "
        "it live.",
        # The step reads the console's `call_mistake_fix_*` settings instead
        # (`effective_limits`); these two are the registry's shape only.
        max_attempts=2,
        cooldown_s=30 * 60,
        blast_radius="agent",
    ),
    Playbook(
        key=SPEECH_HABIT_FIX,
        title="Fix an agent's speech habits in its call rules",
        triggers=(),
        action="For a habit seen on several of an agent's calls that no script line causes "
        "(the same opening or ending words, a line said twice, textbook words, words in "
        "brackets, a greeting mid-call, long turns), read the agent's own calls for the words "
        "and write them as one block of rules after its call rules; republish its lines and "
        "campaigns. Never the script, the opening, the notices or the truthful answers.",
        verify="On the agent's next calls each habit falls to the console's limit and its "
        "other mistakes do not rise.",
        undo="Put the block before it back with a republish and hand the habit to our team.",
        # The steps read the console's `speech_heal_*` settings; these are the registry's
        # shape only.
        max_attempts=1,
        cooldown_s=60 * 60,
        blast_radius="agent",
        job="heal_speech_habits",
    ),
    Playbook(
        key=VOICE_FALLBACK,
        title="Move an agent off a voice callers cannot hear",
        triggers=(AGENT_VOICE_FAILED, AGENT_SILENT_CALL),
        action="Move the agent to its last working voice (Clear or Studio), or else a voice "
        "added for clients of the same gender and language, with a verified publish; tell "
        "the owner. Never the script, the opening or the notices.",
        verify="Studio: passing probes of the failed voice on our key, and the voice "
        "provider not reporting a fault. Clear: the platform reporting calls working, time on "
        "the backup, and clean calls on other agents of that voice. Then the voice goes back "
        "and is watched.",
        undo="Put the agent back on its own voice with a verified publish; a relapse in the "
        "watch puts the backup voice back and pages. The owner choosing a voice stands it down.",
        # The step reads the console's `healer_voice_*` settings instead (`effective_limits`).
        max_attempts=1,
        cooldown_s=10 * 60,
        blast_radius="agent",
        introduced=date(2026, 11, 13),
    ),
    Playbook(
        key=VOICE_DOMAIN_OUTAGE,
        title="Failures callers hear on one voice or voice provider",
        triggers=(VOICE_DOMAIN_FAILING,),
        action="Open one incident and page for agents failing together on one voice or our "
        "voice key, instead of one page per agent.",
        verify="The scorer closes it once no agent of that voice failed inside the window.",
        undo="Not applicable.",
        max_attempts=0,
        cooldown_s=15 * 60,
        blast_radius="platform",
        automatic=False,
    ),
    Playbook(
        key="line_protection",
        title="Line protection",
        triggers=(AGENT_LINE_BROKEN, AGENT_REPEAT_HANGUPS),
        action="Repair once; if calls still fail, hand callers to the client's own phone "
        "where the platform can, otherwise answer with a polite can't-take-your-call line; "
        "pause the agent's campaigns; tell the client.",
        verify="The agent reads back cleanly and the voice platform has answered without "
        "errors for fifteen minutes; then the line is given back and watched for two hours.",
        undo="Give the line back with a verified publish, resume only the campaigns it "
        "paused, and re-queue attempts that failed during the incident.",
        max_attempts=2,
        cooldown_s=15 * 60,
        blast_radius="agent",
    ),
    Playbook(
        key="engine_outage",
        title="Voice engine outage",
        triggers=(ENGINE_PLATFORM_OUTAGE,),
        action="Post on the status page, protect the line of every agent on the failing "
        "engine, pause their campaigns and page the founder. Calls are never moved to "
        "another engine by themselves.",
        verify="No failures on that engine for fifteen minutes, and it does not report calls down.",
        undo="Give back the lines it held, resume the campaigns it paused, re-queue failed "
        "attempts.",
        max_attempts=1,
        cooldown_s=5 * 60,
        blast_radius="platform",
    ),
    Playbook(
        key=MONEY_REVIEW,
        title="Money: needs your review",
        triggers=("engine_charge_mismatch", "engine_charge_unmatched", "engine_call_cost_variance"),
        action="Open an incident and page. The healer never moves money.",
        verify="A person resolves the incident.",
        undo="Not applicable.",
        max_attempts=0,
        cooldown_s=24 * 60 * 60,
        blast_radius="platform",
        automatic=False,
    ),
    Playbook(
        key=STATUS_POST,
        title="Status page notice",
        triggers=(),
        action="An operator posted a problem on the public status page by hand.",
        verify="The operator resolves it.",
        undo="Take it off the page or resolve it.",
        max_attempts=0,
        cooldown_s=24 * 60 * 60,
        blast_radius="platform",
        automatic=False,
    ),
)

PLAYBOOK_BY_KEY: Final[dict[str, Playbook]] = {p.key: p for p in PLAYBOOKS}
PLAYBOOK_BY_JOB: Final[dict[str, Playbook]] = {p.job: p for p in PLAYBOOKS if p.job}
PLAYBOOK_BY_TRIGGER: Final[dict[str, Playbook]] = {
    code: p for p in PLAYBOOKS for code in p.triggers
}


def paused_keys(raw: str | None = None) -> frozenset[str]:
    """The playbook keys the console paused. Unknown keys are kept so the page can flag them."""
    value = get_settings().healer_paused_playbooks if raw is None else raw
    return frozenset(part.strip() for part in value.split(",") if part.strip())


def unknown_paused_keys() -> tuple[str, ...]:
    return tuple(sorted(paused_keys() - PLAYBOOK_BY_KEY.keys()))


def effective_limits(playbook: Playbook) -> tuple[int, int]:
    """(attempts, seconds between looks) as the playbook's step reads them: the console's
    settings for a playbook that has them, else the registry's numbers."""
    if playbook.key == CALL_MISTAKE_FIX:
        settings = get_settings()
        return settings.call_mistake_fix_max_attempts, settings.call_mistake_fix_wait_minutes * 60
    if playbook.key == VOICE_FALLBACK:
        settings = get_settings()
        return settings.healer_voice_candidates, settings.healer_voice_probe_minutes * 60
    return playbook.max_attempts, playbook.cooldown_s


def shadow_keys(raw: str | None = None) -> frozenset[str]:
    """The playbook keys the console put in dry run (`healer_shadow_playbooks`)."""
    value = get_settings().healer_shadow_playbooks if raw is None else raw
    return frozenset(part.strip() for part in value.split(",") if part.strip())


def in_shadow(key: str, *, today: date | None = None) -> bool:
    """Whether this playbook only records what it would do (D-987): named in the console's
    dry-run list, or shipped fewer than `healer_new_playbook_shadow_days` days ago. A
    playbook that also enforces a hard rule is never in dry run, as no kill switch stops it."""
    playbook = PLAYBOOK_BY_KEY.get(key)
    if playbook is None or not playbook.pausable or not playbook.automatic:
        return False
    if key in shadow_keys():
        return True
    days = get_settings().healer_new_playbook_shadow_days
    if playbook.introduced is None or days <= 0:
        return False
    return ((today or datetime.now(UTC).date()) - playbook.introduced).days < days


def may_run(key: str) -> bool:
    """Whether the kill switches let this playbook act right now (read per call)."""
    playbook = PLAYBOOK_BY_KEY.get(key)
    if playbook is not None and not playbook.pausable:
        return True
    return get_settings().healer_enabled and key not in paused_keys()


__all__ = [
    "AGENT_HEALTH_DEGRADED",
    "AGENT_LINE_BROKEN",
    "AGENT_REPEAT_HANGUPS",
    "AGENT_SILENT_CALL",
    "AGENT_VOICE_FAILED",
    "CALL_MISTAKE_FIX",
    "CALL_MISTAKE_SEEN",
    "ENGINE_PLATFORM_OUTAGE",
    "MONEY_REVIEW",
    "PLAYBOOKS",
    "PLAYBOOK_BY_JOB",
    "PLAYBOOK_BY_KEY",
    "PLAYBOOK_BY_TRIGGER",
    "SPEECH_HABIT_FIX",
    "STATUS_POST",
    "VOICE_DOMAIN_FAILING",
    "VOICE_DOMAIN_OUTAGE",
    "VOICE_FALLBACK",
    "BlastRadius",
    "Playbook",
    "effective_limits",
    "in_shadow",
    "may_run",
    "paused_keys",
    "shadow_keys",
    "unknown_paused_keys",
]
