"""What the founder reads on `/admin/ops/healer`: every incident kind and every incident's
progress, in plain words (founder, 11 Oct 2026).

One catalogue, server-side, because the codes it translates are server facts: the browser
renders `IncidentOut.kind` and `IncidentOut.progress` and never re-derives either. The raw
code still travels beside the words, since ops searches logs by it.

Each `meaning` and `next_step` restates the code's row in `runbooks/alarm-index.md` (and
`runbooks/auto-healer.md` for the healer's own codes), so a change of behaviour there must
change the line here. Admin-only copy: it may name a vendor where the alarm is specific to
it; client screens never read this module.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from apps.api.healer.playbooks import (
    AGENT_HEALTH_DEGRADED,
    AGENT_LINE_BROKEN,
    AGENT_REPEAT_HANGUPS,
    AGENT_SILENT_CALL,
    AGENT_VOICE_FAILED,
    CALL_MISTAKE_REACHING,
    CALL_MISTAKE_SEEN,
    ENGINE_PLATFORM_OUTAGE,
    STATUS_POST,
    VOICE_DOMAIN_FAILING,
)


@dataclass(frozen=True, slots=True)
class IncidentKind:
    #: A short name for the problem, in plain words.
    title: str
    #: One line on what it means.
    meaning: str
    #: One line on what the founder does about it.
    next_step: str


#: Every code an incident can be opened with: each playbook trigger, plus a status post an
#: operator wrote by hand. `tests/healer_wording_test.py` fails when one is missing.
INCIDENT_KINDS: Final[Mapping[str, IncidentKind]] = {
    "outbox_dead_letter": IncidentKind(
        title="Background jobs failed after every retry",
        meaning="Some queued jobs used up all their attempts. The healer puts them back on "
        "the queue, at most twice.",
        next_step="If it is handed to you, follow the webhook delivery runbook, section 3.",
    ),
    AGENT_HEALTH_DEGRADED: IncidentKind(
        title="An agent's calls are going worse than usual",
        meaning="Its call health has been below its own normal level for three 15-minute "
        "windows in a row. The healer is checking and repairing its settings.",
        next_step="If the agent's script is the cause, the client gets a suggested fix to approve.",
    ),
    AGENT_LINE_BROKEN: IncidentKind(
        title="An agent's calls are failing",
        meaning="Most of its recent real calls failed or ended within ten seconds. The healer "
        "repairs once, then holds the line and tells the client if calls still fail.",
        next_step="Watch here. If the line breaks again after being given back, find the "
        "cause (often the agent's script) and turn the line back on.",
    ),
    ENGINE_PLATFORM_OUTAGE: IncidentKind(
        title="A voice engine is down",
        meaning="Several clients' lines on one voice engine broke at once, or that engine "
        "failed many requests in ten minutes or says calls are down. Every line on it is "
        "held, their campaigns paused, and the status page posted.",
        next_step="Confirm with that engine. Do not mark it handled while it still fails: "
        "the healer gives its lines back after 15 quiet minutes.",
    ),
    CALL_MISTAKE_SEEN: IncidentKind(
        title="A mistake on real calls, being fixed in the script",
        meaning="A real call showed a mistake that the script it was spoken from can cause. "
        "Pip rewrites the lines that cause it and puts them on that Inbound line's or campaign's "
        "calls at once. It closes when no line causes it.",
        next_step="If it is handed to you, fix the script with the owner.",
    ),
    CALL_MISTAKE_REACHING: IncidentKind(
        title="A speaking mistake still reaches callers",
        meaning="Agents still make this mistake on real calls although the step that stops it "
        "during the call is on. It is our own call rule, not one client's script.",
        next_step="Open Call mistakes at this kind, read the calls and change the rule.",
    ),
    AGENT_VOICE_FAILED: IncidentKind(
        title="Callers could not hear an agent's voice",
        meaning="A finished call showed the voice failed. The healer moves the "
        "agent to its last working voice (Clear or Studio), tells the owner, and moves it "
        "back once the failed voice is proven working.",
        next_step="If it is handed to you, check the voice (Studio: our Cartesia key and "
        "balance in ops Voices; Clear: Sarvam's status) and choose.",
    ),
    AGENT_SILENT_CALL: IncidentKind(
        title="An answered call was silent",
        meaning="A call was answered but had no conversation at all, or the voice never "
        "reported. Treated like a voice failure: the agent is moved to a working voice.",
        next_step="If it is handed to you, read the call on the admin call view.",
    ),
    AGENT_REPEAT_HANGUPS: IncidentKind(
        title="Callers keep ringing an agent straight back",
        meaning="The same callers rang again within minutes of a short or silent call. The "
        "healer checks the agent's line like a failing one.",
        next_step="If it is handed to you, read the agent's recent calls.",
    ),
    VOICE_DOMAIN_FAILING: IncidentKind(
        title="Callers hear failures on many agents of one voice",
        meaning="Agents on our Studio voice key, on one Clear voice, or on several voices at "
        "once had calls callers could not hear. One incident for all of them.",
        next_step="Check Cartesia's status and our key (Studio) or Sarvam's status "
        "(Clear). It closes itself once the calls are clean again.",
    ),
    "carrier_not_configured": IncidentKind(
        title="A phone company key is missing",
        meaning="A key our own call service needs from the phone company is not saved, so no "
        "call can be made or answered on it.",
        next_step="Save it under Credentials and keys.",
    ),
    "voice_worker_not_configured": IncidentKind(
        title="Our own call service is not set up",
        meaning="It is not made yet, or a key or its address is not saved, so no call can run "
        "on it.",
        next_step="Finish its set-up on the voice engine's page.",
    ),
    "voice_provider_failed": IncidentKind(
        title="Hearing, answering or speaking failed on a call",
        meaning="The company that hears, answers or speaks on our calls failed during one: "
        "Sarvam, Gemini or Cartesia.",
        next_step="If our key was refused, save a working one. Otherwise check that company's "
        "status and our balance there.",
    ),
    "gnani_voice_stood_in": IncidentKind(
        title="Gnani refuses our key",
        meaning="Gnani voices are spoken by a Sarvam voice of the same gender instead. Callers "
        "hear every word.",
        next_step="Save a working Gnani key, or switch Gnani voices for Clear off.",
    ),
    "carrier_balance_unread": IncidentKind(
        title="Plivo's balance cannot be read",
        meaning="Plivo did not give our balance twice in a row, so money running out would not "
        "be seen.",
        next_step="Press Check now in the call service's set-up, and fix the Plivo keys if they "
        "are refused.",
    ),
    "carrier_balance_low": IncidentKind(
        title="Plivo's balance is low",
        meaning="It is below the warning you set. At nothing, every call stops.",
        next_step="Add money in Plivo's console. It is never topped up by itself.",
    ),
    "carrier_balance_critical": IncidentKind(
        title="Plivo's balance is nearly gone",
        meaning="Every call stops when it reaches nothing.",
        next_step="Add money in Plivo's console now.",
    ),
    "voice_loop_down": IncidentKind(
        title="Our own call service is down",
        meaning="It does not answer or takes no calls. Callers get the business's backup phone "
        "or a busy line, and outgoing calls wait.",
        next_step="Look at it in its set-up, then follow the voice worker runbook.",
    ),
    "voice_loop_stood_in": IncidentKind(
        title="Pipecat Cloud answers in our call server's place",
        meaning="Our own server is down or full. Callers are answered, and the first may wait in "
        "silence while a copy starts.",
        next_step="Look at our server. Calls come back to it by themselves.",
    ),
    "voice_server_silent": IncidentKind(
        title="Our call server stopped reporting",
        meaning="It has not said how it is for 15 minutes. Calls may still be fine.",
        next_step="If our call service is down too, look at the host's panel.",
    ),
    "voice_server_disk": IncidentKind(
        title="Our call server's disk is filling up",
        meaning="A full disk stops releases and recordings there.",
        next_step="Clear it with the steps in the alarm list.",
    ),
    "voice_server_steal": IncidentKind(
        title="Our call server is short of processor time",
        meaning="The host is giving it to others. Replies can come late.",
        next_step="Compare the reply times with last week. If they grew, move to a dedicated one.",
    ),
    "voice_server_certificate": IncidentKind(
        title="Our call server's certificate runs out soon",
        meaning="After that day our server takes no calls.",
        next_step="Make a new one, as in the voice worker runbook.",
    ),
    "voice_loop_secret_refused": IncidentKind(
        title="Our call service holds the wrong secret",
        meaning="We refuse every call it opens. On Pipecat Cloud the healer sends it the saved "
        "secret, twice at most.",
        next_step="If it is handed to you, put the saved secret in the service and restart it.",
    ),
    "voice_loop_full": IncidentKind(
        title="Our call service has no room for more calls",
        meaning="It is carrying as many calls as it can at once.",
        next_step="Raise how many calls it carries in its set-up.",
    ),
    "voice_loop_did_not_answer": IncidentKind(
        title="Our call service does not take calls",
        meaning="It says it is well, but calls connect to it and it never takes them.",
        next_step="Suspect the last release: put the one before it back.",
    ),
    "pipecat_cloud_unread": IncidentKind(
        title="Pipecat Cloud does not answer us",
        meaning="Calls go on, but if our call service stopped there we would not see it.",
        next_step="Check the Pipecat Cloud key in the call service's set-up, then Pipecat "
        "Cloud's own status.",
    ),
    "pipecat_cloud_secret_not_synced": IncidentKind(
        title="The new secret did not reach Pipecat Cloud",
        meaning="Our call service there still holds the old one, so every call it opens is "
        "refused.",
        next_step="Press Sync secret in the Pipecat Cloud panel.",
    ),
    "pipecat_cloud_loop_not_restarted": IncidentKind(
        title="Our call service did not restart with its new secret",
        meaning="The new secret is saved on Pipecat Cloud, but the service still runs on the "
        "old one and every call it opens is refused.",
        next_step="Press Sync secret again, or redeploy it on Pipecat Cloud.",
    ),
    "engine_dial_setup_refused": IncidentKind(
        title="The phone company refuses our outgoing calls",
        meaning="It refuses them because of our account with it, not the person called. Nothing "
        "rings until that is fixed.",
        next_step="Read the reason in the steps, then fix it in the phone company's console.",
    ),
    "carrier_lines_busy": IncidentKind(
        title="Every line is in use",
        meaning="Outgoing calls wait for a free line and go out as lines come free.",
        next_step="Nothing, unless it stays: then raise Simultaneous calls on the voice "
        "engine's page.",
    ),
    STATUS_POST: IncidentKind(
        title="A notice posted on the status page",
        meaning="Someone on the team posted this problem on the public status page by hand.",
        next_step="Mark it as handled when the problem is over; the status page then shows "
        "it as resolved.",
    ),
}


def incident_kind(code: str) -> IncidentKind:
    """The catalogue entry for `code`. A code missing from it still renders, as itself,
    rather than failing the whole list; the test keeps that from shipping."""
    kind = INCIDENT_KINDS.get(code)
    if kind is not None:
        return kind
    return IncidentKind(
        title=code.replace("_", " ").capitalize(),
        meaning="No plain description is recorded for this problem yet.",
        next_step="Look the code up in the alarm index.",
    )


def _tries(n: int) -> str:
    return "1 try" if n == 1 else f"{n} tries"


#: Where a held line's callers go, by the hold `apply_healer_silence` reported.
_HELD: Final[Mapping[str, str]] = {
    "forwarded": "Line held: callers are sent to the client's backup phone",
    "paused": "Line held: callers hear a polite can't-take-your-call message",
    "held": "Line held: its numbers were already taken off",
}


def progress(
    *,
    playbook: str,
    automatic: bool,
    state: str,
    attempts: int,
    last_outcome: str | None,
    escalated: bool = False,
) -> str:
    """Where the incident stands, in one plain line. `last_outcome` is the vocabulary
    `apps/workers/healer.py` writes; `signal:<name>` is the scorer's worst signal.
    `escalated` says it was handed to a person before it closed."""
    outcome = last_outcome or ""
    if state == "resolved":
        reason = closed_reason_of(outcome)
        if reason is not None:
            return closed_words(reason).removesuffix(".")
        if outcome == "undone":
            return "The owner undid the script fix"
        if outcome == "restored_by_person":
            return "Marked as handled by a person"
        if outcome == "shadow":
            return "Dry run: recorded what it would do, changed nothing"
        if outcome == "stood_down":
            return "The owner chose the agent's voice; the healer stood down"
        if outcome == "verified" and escalated:
            return "Cleared on its own after it was handed to you"
        if outcome == "verified":
            if attempts == 0:
                return "Fixed automatically"
            return f"Fixed automatically after {_tries(attempts)}"
        if outcome == "no_longer_judged":
            return "Closed: too few calls on the voice engine in use to say it still happens"
        if outcome == "no_job":
            return "Closed: the call was on no line or campaign, so there was no script to fix"
        if outcome == "reviewed":
            return "Closed: the owner looked at the fix on its line or campaign"
        return "Closed"
    if outcome == "waiting":
        return "Waiting for a chance to fix the script (a draft already open or no AI allowance)"
    if outcome == "paused":
        return "Waiting: this repair is switched off in configuration"
    if outcome == "voice_waiting":
        return "Waiting: line protection holds this agent's line"
    if playbook == STATUS_POST:
        return "Posted by hand; stays up until you mark it as handled"
    if state == "escalated":
        if not automatic:
            return "Not fixable automatically, handed to you"
        if outcome == "rolled_back":
            return "Script fix did not hold; the old script is back and it is handed to you"
        if outcome == "held_for_person":
            return "Line broke again after it was given back; held until you turn it back on"
        if attempts == 0:
            return "Handed to you"
        return f"Automatic fix tried {_tries(attempts)} without clearing it; handed to you"
    if state == "open":
        if not automatic:
            return "Just found; being handed to you"
        return "Just found; the automatic fix runs on the next minute's check"
    # mitigated: the healer has acted and is waiting to see whether it worked.
    if outcome == "fix_requested":
        return "Pip is rewriting the lines that cause it"
    if outcome == "fix_proposed":
        return "Fix drafted on its line or campaign; waiting for the owner to look at it"
    if outcome == "fix_live":
        return "Script fix live; watching the next calls"
    if outcome == "voice_switched":
        return "On a backup voice; checking the failed voice until it is proven working"
    if outcome == "voice_probation":
        return "Own voice given back; watching its next calls"
    if outcome == "held":
        return "Every line held; waiting for 15 quiet minutes"
    if outcome == "restoring":
        return "Platform quiet again; giving lines back, the rest in 5 minutes"
    if outcome.startswith("held:"):
        return _HELD.get(outcome.removeprefix("held:"), "Line held") + "; checking every 15 minutes"
    if outcome == "probation":
        return "Line given back; watching it for two hours"
    if outcome == "passing":
        return "Clears by itself; nothing for you to do"
    if outcome == "repaired":
        return "Repaired; checking that calls work again"
    if outcome == "act_failed":
        return f"Fix attempt {attempts} hit an error; checking again shortly"
    return f"Automatic fix tried ({_tries(attempts)}); checking that it worked"


# --- waiting, stopped, closed (D-1135) ------------------------------------------------------

#: What an open problem waits for, outside the healer. The first five are
#: `heal_incidents.waiting_for`; the rest are read off a problem's last outcome.
WAITING: Final[Mapping[str, str]] = {
    "agent_not_live": "The agent is not live on the voice engine in use. "
    "It is checked again when it goes live.",
    "engine_keys": "The voice engine's keys are not saved.",
    "carrier_keys": "The phone company's keys are not saved.",
    "owner_draft": "A draft of the script is waiting for the owner to keep or discard it.",
    "client_allowance": "The client's AI allowance is used up.",
    "pip_off": "The owner has Pip switched off.",
    "hand_written": "The script is hand-written, and Pip never writes over one.",
    "script_turn": "Waiting for a turn to change the script.",
    "line_held": "Line protection is holding this agent's line.",
    "switched_off": "This repair is switched off in configuration.",
}

#: The words `workers/mistake_fix` gives for waiting, and the wait each one is.
_WAIT_NOTES: Final = (
    ("draft is open", "owner_draft"),
    ("allowance", "client_allowance"),
    ("Pip is off", "pip_off"),
    ("hand-written", "hand_written"),
)

#: Why a problem closed without a repair (`heal_incidents.closed_reason`).
CLOSED: Final[Mapping[str, str]] = {
    "retired_engine": "No longer relevant: its calls ran on the old voice engine, now removed.",
    "agent_gone": "No longer relevant: the agent was archived or deleted.",
    "client_closed": "No longer relevant: the client's account is closed.",
    "cause_gone": "No longer relevant: what caused it is gone.",
    "not_in_script": "Not caused by the script; handled by the speech rules.",
    "duplicate": "Joined to the same problem, which was already listed.",
    "by_person": "Marked as handled by a person.",
}

#: Why a script fix was handed to a person (`agent_mistake_fixes.ended_because`).
_STOPPED: Final[Mapping[str, str]] = {
    "no_script_cause": "Only the opening or its notices cause it, and Pip never changes those.",
    "came_back": "The fix went in and the mistake came back.",
    "worse": "Other mistakes rose after the fix, so the old script was put back.",
    "owner": "The owner undid the fix.",
    "script_changed": "The script changed after the fix was made.",
    "agent_gone": "The agent was archived or deleted.",
    "no_job": "The call was on no line or campaign, so there is no script to change.",
}


def waiting_words(code: str) -> str:
    """What a problem waits for. A code this build does not know still reads as a wait."""
    return WAITING.get(code, "Waiting for something outside the healer.")


def own_service_why(waits: str | None, note: str | None) -> str | None:
    """Why a problem of our own call service is a person's, from what the healer found
    (`workers/own_loop_heal.Trouble.detail`)."""
    if not note:
        return None
    if note.startswith("refused: "):
        return "A key saved for it is refused. Save a working one."
    if waits and note.startswith("not saved: "):
        return waiting_words(waits)
    said = note.replace("_", " ")
    return f"{said[0].upper()}{said[1:]}."


def waiting_code(note: str | None) -> str:
    """Which wait a step's own note describes."""
    return next((code for words, code in _WAIT_NOTES if words in (note or "")), "script_turn")


def closed_reason_of(last_outcome: str | None) -> str | None:
    """The reason in a last outcome written as `closed:<reason>`, or None."""
    kind, _, reason = (last_outcome or "").partition(":")
    return reason if kind == "closed" and reason else None


def closed_words(reason: str) -> str:
    """Why a problem closed. A reason this build does not know still reads as a close."""
    return CLOSED.get(reason, "Closed: no longer relevant.")


def stopped_words(ended_because: str, *, attempts: int, note: str | None) -> str:
    """Why the healer handed a script fix to a person."""
    if ended_because == "attempts_spent":
        return f"Pip rewrote the line ({_tries(attempts)}) and the check still finds the mistake."
    if ended_because == "waited_too_long":
        code = waiting_code(note)
        why = "" if code == "script_turn" else f" {waiting_words(code)}"
        return f"Pip never got a turn to change the script.{why}"
    return _STOPPED.get(ended_because, "Pip could not fix this one.")


# --- results and scheduled checks -----------------------------------------------------------

_REPAIRED: Final[Mapping[str, str]] = {
    "call_mistake_fix": "Rewrote the line in the script, and the check is clean.",
    "speech_habit_fix": "Wrote a rule for it into the agent's call rules.",
    "voice_fallback": "Moved the agent to a working voice, then back to its own.",
    "line_protection": "Protected the line, then gave it back working.",
    "agent_repair": "Put the agent's settings back.",
    "outbox_replay": "Ran the failed jobs again.",
    "engine_outage": "Held the lines, then gave them back.",
}
_UNDONE: Final[Mapping[str, str]] = {
    "call_mistake_fix": "The old script was put back.",
    "speech_habit_fix": "Took the rule out of the agent's call rules again.",
}


def repaired_words(playbook: str) -> str:
    return _REPAIRED.get(playbook, "Repaired, and the check is clean.")


def undone_words(playbook: str) -> str:
    return _UNDONE.get(playbook, "The change was put back as it was.")


#: A sweep's own summary (`healer_sweep`'s detail) that found something out of place, and one
#: that had something to look at.
_FOUND: Final = re.compile(r"(?:\bdrifted=|'(?:unknown_to_us|missing_at_vendor|stranded)': )[1-9]")
_LOOKED_AT_NOTHING: Final = re.compile(r"\b(?:checked|due)=0\b|\bskipped\b")
_LOOKED: Final = re.compile(r"\b(?:checked|due)=[1-9]")


def check_found(detail: str | None) -> bool:
    return bool(_FOUND.search(detail or ""))


def check_looked(detail: str | None) -> bool:
    """Whether a run had anything to check. One whose summary does not say is taken to."""
    said = detail or ""
    return bool(_LOOKED.search(said)) or not _LOOKED_AT_NOTHING.search(said)


def check_line(*, runs: int, failed: int, changed: int, looked: bool) -> str:
    """A check's window in one line: "48 runs, nothing to fix"."""
    parts = ["1 run" if runs == 1 else f"{runs} runs"]
    if failed:
        parts.append(f"{failed} failed")
    if changed:
        parts.append(f"found something to fix {changed} time{'' if changed == 1 else 's'}")
    elif not looked and failed < runs:
        parts.append("nothing to check yet")
    elif not failed:
        parts.append("nothing to fix")
    return ", ".join(parts)


#: A code and its user-safe words, as a run that failed on a `ProblemError` records them;
#: runs recorded before D-1135 hold the class name alone.
_PROBLEM: Final = re.compile(
    r"^(?:ProblemError\W*)?(?P<code>[a-z][a-z0-9]*(?:_[a-z0-9]+)+)\W*(?P<words>.*)$", re.S
)
_NO_ANSWER: Final = re.compile(r"Timeout|Connect|Network|ReadError", re.I)


def may_be_missing_keys(detail: str | None) -> bool:
    """Whether a failed run's reason is a service that refused, which a missing key explains
    better than the refusal does."""
    said = detail or ""
    return said.startswith("ProblemError") or _PROBLEM.match(said) is not None


def failure_words(detail: str | None) -> str:
    """Why a scheduled check failed, from what the run recorded."""
    said = (detail or "").strip()
    found = _PROBLEM.match(said)
    if found and found["words"].strip():
        return found["words"].strip()
    if found or said.startswith("ProblemError"):
        return "A service this check depends on refused it. The run recorded no more than that."
    if _NO_ANSWER.search(said):
        return "The other side did not answer. The next run tries again."
    return "It stopped on an error of ours. The server log has the details."


__all__ = [
    "CALL_MISTAKE_REACHING",
    "CLOSED",
    "INCIDENT_KINDS",
    "WAITING",
    "IncidentKind",
    "check_found",
    "check_line",
    "check_looked",
    "closed_reason_of",
    "closed_words",
    "failure_words",
    "incident_kind",
    "may_be_missing_keys",
    "own_service_why",
    "progress",
    "repaired_words",
    "stopped_words",
    "undone_words",
    "waiting_code",
    "waiting_words",
]
