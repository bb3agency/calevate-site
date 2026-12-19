"""Does an alarm reach a human? (OPERATIONS §4 "alerts to WhatsApp/email to Sri";
§8 pre-launch gate "alerts firing to Sri's phone").

`alert()` used to write an ERROR log line and stop. Every alarm in this repo — an
exhausted outbound webhook, an unkeyable engine payload, a stalled post-call pipeline,
a bad Razorpay signature, a refused escalation — fired into a log nobody reads at 3am.
These tests pin the four properties that make the difference between "logged" and
"reached a human":

1. it is DELIVERED, through the transport that already exists (`core/transport.py`),
2. it never blocks the caller — `alert()` runs on the voice-runtime ack path, whose
   entire budget is 500ms (hard rule 3), and SMTP has a 15-second timeout,
3. it is deduplicated and rate limited, because 4,000 copies is the same as none,
4. it carries ids and never a phone number (hard rule 6).
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Any

import pytest
from apps.api.core import alert_admission, alerting
from apps.api.core.alarm_severity import ALARM_SEVERITY
from apps.api.core.settings import get_settings

REPO_ROOT = Path(__file__).resolve().parents[1]
OPERATOR = "sri@whybvoice.com"
PLANTED_PHONE = "+919876543210"


class RecordingTransport:
    """Stands in for `core/transport.py`'s SMTP/console/null trio."""

    name = "recording"

    def __init__(self, *, succeed: bool = True) -> None:
        self.succeed = succeed
        self.sent: list[dict[str, Any]] = []
        self.threads: list[str] = []
        self.arrived = threading.Event()

    def send(self, *, to: str, subject: str, body: str, html: str | None = None) -> bool:
        # `html` accepted because `transport.Transport` declares it (the branded
        # alternative, `workers/email_render`). A double whose signature has drifted from
        # the Protocol stops being evidence about the real call — which is what
        # `tests/auth_email_delivery_test` exists to catch.
        self.sent.append({"to": to, "subject": subject, "body": body, "html": html})
        self.threads.append(threading.current_thread().name)
        self.arrived.set()
        return self.succeed


@pytest.fixture
def transport(monkeypatch: pytest.MonkeyPatch) -> RecordingTransport:
    """A configured operator address + a transport we can look inside."""
    from apps.api.core import transport as transport_module

    alerting.reset_alerts()
    recorder = RecordingTransport()
    monkeypatch.setattr(transport_module, "get_transport", lambda _purpose=None: recorder)
    monkeypatch.setattr(get_settings(), "alerts_email", OPERATOR)
    # The delivery retry is a real sleep in a background thread; tests must not pay it.
    monkeypatch.setattr(alerting, "DELIVERY_RETRY_DELAY_S", 0.0)
    yield recorder
    alerting.reset_alerts()


#: A `page` code, and it has to be one since D-591: only that rung leaves the building
#: (`core/alarm_severity.py`), and a file whose whole subject is "does an alarm reach a
#: human" must fire an alarm that is meant to. `auth_email_exhausted` is WORKER_DELIVERY
#: like the `outbound_webhook_exhausted` that used to be here, and it pages for a reason
#: this file can appreciate: nobody can sign in, over the same transport these alerts use.
#: The tests that deliberately fire MADE-UP codes below are unchanged and are now also
#: negative controls for the `page` default an unclassified code gets.
PAGING_CODE = "auth_email_exhausted"


def _fire(code: str = PAGING_CODE, **ids: str) -> None:
    alerting.alert("WORKER_DELIVERY", code, detail="delivery ladder exhausted", **ids)


def _delivered(recorder: RecordingTransport, expected: int = 1) -> list[dict[str, Any]]:
    assert alerting.flush_alerts(timeout=5.0), "alert delivery did not drain"
    assert len(recorder.sent) == expected, f"expected {expected} deliveries, got {recorder.sent}"
    return recorder.sent


# --- 1. it reaches a human ----------------------------------------------------


def test_an_alert_is_delivered_to_the_operator(transport: RecordingTransport) -> None:
    _fire(tenant_id="019f-abc", call_id="019f-def")

    (message,) = _delivered(transport)
    assert message["to"] == OPERATOR
    # The subject is what a phone shows on the lock screen: the code has to be in it.
    assert PAGING_CODE in message["subject"]
    assert "WORKER_DELIVERY" in message["body"]
    assert "019f-abc" in message["body"]
    assert "019f-def" in message["body"]
    assert message["html"] is not None and "019f-abc" in message["html"], "multipart: HTML too"


def test_a_mail_that_cannot_be_designed_still_pages(
    transport: RecordingTransport, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_args: object) -> object:
        raise ValueError("the alarm index is not valid UTF-8")

    monkeypatch.setattr(alerting, "_compose", broken)
    alerting.alert("WORKER_DELIVERY", PAGING_CODE, detail="call +919876543210 failed")

    (message,) = _delivered(transport)
    assert PAGING_CODE in message["subject"]
    assert "WORKER_DELIVERY" in message["body"]
    assert "9876543210" not in message["body"], "the bare mail is redacted like the designed one"


def test_nothing_is_delivered_when_no_operator_address_is_configured(
    transport: RecordingTransport, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The local/test default. An unconfigured deployment logs and says so at boot —
    it does not silently build a message and drop it."""
    monkeypatch.setattr(get_settings(), "alerts_email", None)

    _fire()

    assert alerting.flush_alerts(timeout=2.0)
    assert transport.sent == []


# --- 2. it never blocks the caller -------------------------------------------


def test_delivery_happens_off_the_calling_thread(transport: RecordingTransport) -> None:
    """Hard rule 3: `alert()` is called from the voice-runtime webhook handler, which
    has 500ms to ack. `SmtpTransport` waits up to 15 seconds for a socket."""
    _fire()
    caller = threading.current_thread().name

    _delivered(transport)
    assert transport.threads[0] != caller
    assert transport.threads[0].startswith("whyb-alert")


def test_alerting_does_not_pull_worker_code_into_the_voice_runtime_process() -> None:
    """The transport lives in `apps.workers`, which voice-runtime is forbidden to hold
    (tests/voice_runtime_import_surface_test.py: "worker code — hard rule 3 defers all
    real work to ARQ"). The import is therefore made INSIDE the delivery thread, and
    only when there is an operator address to deliver to — so a process that only ever
    imports and calls `alert()` still holds none of it.

    Asserted in a subprocess for the same reason that file gives: this pytest process
    has already imported the entire monolith.
    """
    probe = """
import json, sys
sys.path.insert(0, ".")
from apps.api.core.alerting import alert
alert("ROUTE_HANDLER", "webhook_unkeyable", engine="bolna")
with open(sys.argv[1], "w") as handle:
    json.dump(sorted(m for m in sys.modules if m.startswith("apps.workers")), handle)
"""
    out = Path(tempfile.gettempdir()) / f"whyb-alert-surface-{uuid.uuid4().hex}.json"
    try:
        proc = subprocess.run(
            [sys.executable, "-c", probe, str(out)],
            cwd=REPO_ROOT,
            env={**os.environ, "PYTHONPATH": "", "ALERTS_EMAIL": ""},
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr[-3000:]
        assert Path(out).read_text(encoding="utf-8") == "[]", (
            "alert() imported worker code on the caller"
        )
    finally:
        out.unlink(missing_ok=True)


# --- 3. an alert storm is one message, not four thousand ----------------------


def test_repeat_occurrences_inside_the_window_collapse_into_one_delivery(
    transport: RecordingTransport,
) -> None:
    for _ in range(200):
        _fire(tenant_id="019f-abc")

    (message,) = _delivered(transport)
    assert PAGING_CODE in message["subject"]


def _freeze_clock(monkeypatch: pytest.MonkeyPatch, start: float = 1_000.0) -> dict[str, float]:
    """Hold BOTH alerting clocks still, and move them together.

    There are two, and they are different on purpose: `alerting._now` is
    `time.monotonic()` (per-process, seconds) and `alert_admission._now_ms` is
    `time.time()` in milliseconds, because the shared window is compared across processes
    and a monotonic epoch is meaningless there (D-160).

    They are patched TOGETHER from one dict because patching one is a silent wrong answer,
    not a failure: a test that advanced only the local clock past the 15-minute window
    would watch the alarm stay suppressed by the Redis marker and read as "re-notification
    is broken". Returning the dict — rather than exposing two setters — makes advancing
    one without the other impossible to express.
    """
    clock = {"t": start}
    monkeypatch.setattr(alerting, "_now", lambda: clock["t"])
    monkeypatch.setattr(alert_admission, "_now_ms", lambda: clock["t"] * 1000.0)
    return clock


def test_an_ongoing_condition_mails_once_however_long_it_lasts(
    transport: RecordingTransport, monkeypatch: pytest.MonkeyPatch
) -> None:
    """THE 26-MESSAGE THREAD (D-591), and this test used to assert the opposite.

    It was written to Alertmanager's `repeat_interval` shape — "the alarm re-notifies
    once the window passes" — and that is precisely the behaviour that put twenty-six
    copies of one already-diagnosed `fx_rate_stale` in the founder's inbox in an evening.
    An ongoing condition answers "have I mailed this in the last fifteen minutes?" with
    "no" four times an hour, forever.

    The question is now "is this condition already known", answered by the open EPISODE in
    `platform_alerts` (`core/alert_records.py`). So: one email at onset, and the repeats
    are COUNTED — 200 occurrences reach the row, not the inbox. The count that used to
    ride the second message rides `/admin/ops/alerts` instead, where it is legible next to
    when the condition started.

    `tests/alert_severity_test.py` pins the count on the row and the clear notice that
    ends the episode; what this file pins is that the second email does not happen.
    """
    clock = _freeze_clock(monkeypatch)

    for _ in range(200):
        _fire()
    # DRAIN BEFORE MOVING TIME. The two windows are stamped at different moments: the
    # in-process one when `alert()` is called, the shared one when the delivery thread
    # actually sends (D-160) — so a clock advanced while a notice is still queued lands
    # both stamps on one instant and the test asserts the scheduler instead of the window.
    assert alerting.flush_alerts(timeout=5.0)
    clock["t"] += alerting.ALERT_REPEAT_INTERVAL_S + 1
    _fire()

    (only,) = _delivered(transport, expected=1)
    assert "suppressed" not in only["body"]


def test_a_storm_of_distinct_codes_is_capped_by_the_rate_limit(
    transport: RecordingTransport, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Dedupe alone does not survive a bad deploy: 500 DIFFERENT codes are 500
    different fingerprints. The token bucket is the second bound, and what it drops is
    counted and reported rather than vanishing."""
    clock = _freeze_clock(monkeypatch)

    for index in range(500):
        _fire(code=f"code_{index}")

    # Five hundred database writes: the bound is for a hang, not a speed test.
    assert alerting.flush_alerts(timeout=60.0)
    assert len(transport.sent) == alerting.ALERT_BURST

    # A token refills, and the alert that rides it carries the toll.
    clock["t"] += 3600.0 / alerting.ALERT_BUDGET_PER_HOUR + 1
    _fire(code="after_the_storm")
    assert alerting.flush_alerts(timeout=5.0)
    assert "rate limit" in transport.sent[-1]["body"]
    assert str(500 - alerting.ALERT_BURST) in transport.sent[-1]["body"]


def test_the_bucket_names_the_alarms_it_ate(
    transport: RecordingTransport, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A count is not an alert. "12 other alerts were dropped" tells an operator that
    something was silenced and gives them no way to find out what.

    That matters because the bucket is ONE shared resource and the codes drawing on it
    are not equally important. `webhook_source_rejected` and
    `clerk_webhook_bad_signature` fire from anywhere on the internet with no credential;
    `postcall_pipeline_stalled` is the alarm the product exists to raise. Dedupe means a
    stranger's repeats are free, so they cannot hold a fingerprint down — but they CAN
    empty the burst, and the refill is one token every three minutes. The codes have to
    ride along.
    """
    clock = _freeze_clock(monkeypatch)

    for index in range(alerting.ALERT_BURST):
        _fire(code=f"attacker_probe_{index}")  # drains the bucket
    alerting.alert("WORKER_STALL", "postcall_pipeline_stalled", detail="no jobs in 10m")
    alerting.alert("WORKER_STALL", "postcall_pipeline_stalled", detail="no jobs in 11m")
    alerting.alert("OUTBOX_DISPATCH", "outbox_dead_letter", detail="3 rows")

    assert alerting.flush_alerts(timeout=5.0)
    assert len(transport.sent) == alerting.ALERT_BURST, "the real alarms were dropped"

    clock["t"] += 3600.0 / alerting.ALERT_BUDGET_PER_HOUR + 1
    _fire(code="the_next_thing_that_broke")
    assert alerting.flush_alerts(timeout=5.0)

    body = transport.sent[-1]["body"]
    assert "postcall_pipeline_stalled x2" in body, "the operator must learn WHICH alarm was eaten"
    assert "outbox_dead_letter x1" in body
    # Most frequent first: the phone shows the top of the list.
    assert body.index("postcall_pipeline_stalled") < body.index("outbox_dead_letter")


def test_a_page_the_bucket_refuses_is_still_recorded_on_the_console(
    transport: RecordingTransport, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bucket bounds MAIL, not the record (D-591: every alarm is a row). It used to drop
    the notice outright, so in a storm `/admin/ops/alerts` showed the six codes that mailed
    and nothing of the rest. A refused `page` is now queued record-only, mailed as soon as
    a token returns, and its later occurrences are counted onto the same row."""
    clock = _freeze_clock(monkeypatch)
    recorded: list[alerting.AlertNotice] = []
    monkeypatch.setattr(alerting, "_record_alert", lambda notice: recorded.append(notice))

    for index in range(alerting.ALERT_BURST):
        _fire(code=f"burst_{index}")
    alerting.alert("WORKER_STALL", "postcall_pipeline_stalled", detail="no jobs in 10m")
    alerting.alert("WORKER_STALL", "postcall_pipeline_stalled", detail="no jobs in 11m")
    assert alerting.flush_alerts(timeout=5.0)

    assert len(transport.sent) == alerting.ALERT_BURST
    stalled = [n for n in recorded if n.code == "postcall_pipeline_stalled"]
    assert len(stalled) == 1, "a page the bucket refused never reached the console"
    assert stalled[0].mail_allowed is False

    # A token returns: the next occurrence MAILS, inside the same window, and carries the
    # occurrence that was counted while it waited.
    clock["t"] += 3600.0 / alerting.ALERT_BUDGET_PER_HOUR + 1
    alerting.alert("WORKER_STALL", "postcall_pipeline_stalled", detail="no jobs in 15m")
    assert alerting.flush_alerts(timeout=5.0)
    assert transport.sent[-1]["subject"].endswith("(postcall_pipeline_stalled)")
    assert "1 further occurrence" in transport.sent[-1]["body"]
    assert "postcall_pipeline_stalled x2" in transport.sent[-1]["body"]


def test_a_record_only_notice_does_not_swallow_the_dropped_codes_report(
    transport: RecordingTransport, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The dropped-codes line is printed only in a mail, so it must ride a notice that WILL
    be mailed. A `record` code flushed between the drop and the next page used to take the
    counters with it, and the operator never learned which alarm the bucket ate."""
    clock = _freeze_clock(monkeypatch)
    monkeypatch.setattr(alerting, "_record_alert", lambda notice: None)

    for index in range(alerting.ALERT_BURST):
        _fire(code=f"burst_{index}")
    alerting.alert("WORKER_STALL", "postcall_pipeline_stalled", detail="dropped")
    alerting.alert("ROUTE_HANDLER", "csp_violation", detail="a record-rung code")
    assert alerting.flush_alerts(timeout=5.0)

    clock["t"] += 3600.0 / alerting.ALERT_BUDGET_PER_HOUR + 1
    _fire(code="the_next_page")
    assert alerting.flush_alerts(timeout=5.0)
    assert "postcall_pipeline_stalled x1" in transport.sent[-1]["body"]


def test_the_named_dropped_codes_are_bounded(
    transport: RecordingTransport, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The dict that holds them is a module global and the thing that fills it is a
    storm — unbounded here would be the memory leak the queue cap already refuses. The
    TOTAL is still reported for everything the list could not name."""
    clock = _freeze_clock(monkeypatch)

    for index in range(200):
        _fire(code=f"code_{index}")
    # DRAIN BEFORE MOVING TIME. The two windows are stamped at different moments: the
    # in-process one when `alert()` is called, the shared one when the delivery thread
    # actually sends (D-160) — "a human has been told" is true at send time, not at queue
    # time. So a clock advanced while a notice is still queued lands BOTH stamps on the
    # same instant and the second alert reads as a repeat. Flushing first makes the test
    # assert the window rather than the scheduler.
    assert alerting.flush_alerts(timeout=60.0)

    clock["t"] += 3600.0 / alerting.ALERT_BUDGET_PER_HOUR + 1
    _fire(code="after")
    assert alerting.flush_alerts(timeout=60.0)

    body = transport.sent[-1]["body"]
    named = [line for line in body.splitlines() if line.startswith("dropped:")]
    assert len(named) == 1
    assert named[0].count(" x") == alerting.ALERT_DROPPED_CODES_MAX
    assert str(200 - alerting.ALERT_BURST) in body, "the total covers what the list could not"


def test_two_crash_classes_do_not_share_one_suppression_slot(
    transport: RecordingTransport,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The class of defect D-147 found ONE instance of.

    `_admit` fingerprints on `stage:code` and holds a fingerprint for fifteen minutes, so
    a single `unhandled_exception` code shared by every crash in the service means the
    first crash class to fire silences every other one for a quarter of an hour. An
    uncaught `ClientDisconnect` — free, from anywhere, indistinguishable from a flaky
    mobile network — did exactly that to the voice-runtime receiver. Catching it fixed
    one instance; putting the exception TYPE in the code fixes the class.

    Asserted through `alert()` with the codes `install_error_handlers` now builds, rather
    than by driving two crashes, because the property under test is the FINGERPRINT and
    a second app-level crash would only re-prove that a 500 alerts.

    `unhandled_exception` is an `attention` code, which is not mailed; it is lifted to
    `page` here so the fingerprint can be observed at the transport.
    """
    monkeypatch.setitem(ALARM_SEVERITY, "unhandled_exception", "page")
    alerting.alert("ROUTE_HANDLER", "unhandled_exception:ClientDisconnect", detail="…")
    alerting.alert("ROUTE_HANDLER", "unhandled_exception:ClientDisconnect", detail="…")
    alerting.alert("ROUTE_HANDLER", "unhandled_exception:IntegrityError", detail="…")

    first, second = _delivered(transport, expected=2)
    assert "ClientDisconnect" in first["subject"], "the class is on the lock screen"
    assert "IntegrityError" in second["subject"]
    # The searchable token is unchanged, so a log search for the old code still works.
    assert "unhandled_exception" in first["subject"]


# --- 4. the alarm is not lost, and does not recurse ---------------------------


def test_a_failed_send_does_not_suppress_the_next_occurrence(
    monkeypatch: pytest.MonkeyPatch, transport: RecordingTransport
) -> None:
    """The dedupe window means "a human has been told". A transport that returned
    False told nobody, so the stamp is not kept — otherwise one SMTP blip silences the
    alarm for the whole window."""
    transport.succeed = False

    _fire()
    assert alerting.flush_alerts(timeout=5.0)
    # Two attempts for the first occurrence (one retry), then the stamp is dropped.
    assert len(transport.sent) == 2

    _fire()
    assert alerting.flush_alerts(timeout=5.0)
    assert len(transport.sent) == 4


def test_a_transport_that_alerts_does_not_recurse(
    monkeypatch: pytest.MonkeyPatch, transport: RecordingTransport
) -> None:
    """ "The alert is that the outbox is broken" must not become an infinite loop when
    the alerting path itself trips something that alerts."""

    class ReentrantTransport(RecordingTransport):
        def send(self, *, to: str, subject: str, body: str, html: str | None = None) -> bool:
            alerting.alert("CORE_LOGIC", "raised_from_inside_delivery")
            return super().send(to=to, subject=subject, body=body)

    from apps.api.core import transport as transport_module

    reentrant = ReentrantTransport()
    monkeypatch.setattr(transport_module, "get_transport", lambda _purpose=None: reentrant)

    _fire()

    assert alerting.flush_alerts(timeout=5.0)
    assert len(reentrant.sent) == 1


def test_a_raising_transport_does_not_reach_the_caller(
    monkeypatch: pytest.MonkeyPatch, transport: RecordingTransport
) -> None:
    """`alert()` is called from an exception handler and from a signal handler. It is
    not allowed to raise on top of the failure it is reporting."""

    class Exploding:
        name = "exploding"

        def send(self, **_: Any) -> bool:
            raise RuntimeError("smtp exploded")

    from apps.api.core import transport as transport_module

    monkeypatch.setattr(transport_module, "get_transport", lambda _purpose=None: Exploding())

    _fire()  # must not raise
    assert alerting.flush_alerts(timeout=5.0)

    # And the thread survives to deliver the next one.
    monkeypatch.setattr(transport_module, "get_transport", lambda _purpose=None: transport)
    _fire(code="after_the_explosion")
    assert alerting.flush_alerts(timeout=5.0)
    assert len(transport.sent) == 1


# --- 5. hard rule 6 -----------------------------------------------------------


def test_a_planted_phone_number_does_not_survive_into_a_delivered_alert(
    transport: RecordingTransport,
) -> None:
    """An alert body is a message leaving the building. `detail` is authored by us but
    is frequently an upstream error string, and an id kwarg is whatever the call site
    passed."""
    alerting.alert(
        "WORKER_TERMINAL",
        "post_call_abandoned",
        detail=f"could not reach {PLANTED_PHONE}",
        tenant_id="019f-abc",
        caller_phone=PLANTED_PHONE,
    )

    (message,) = _delivered(transport)
    assert PLANTED_PHONE not in message["body"]
    assert "9876543210" not in message["body"]
    assert "[phone]" in message["body"] or "[redacted]" in message["body"]
    assert "019f-abc" in message["body"], "ids must survive — they are the whole point"


def test_a_transcript_shaped_detail_is_truncated_not_forwarded(
    transport: RecordingTransport,
) -> None:
    transcript = "caller said: " + ("i want an appointment tomorrow morning please " * 20)

    alerting.alert("CORE_LOGIC", "extraction_failed", detail=transcript, call_id="019f-aaa")

    (message,) = _delivered(transport)
    assert "truncated" in message["body"]
    # Capped by `redact_mapping`: at most the first repetitions of the phrase survive.
    assert message["body"].count("i want an appointment") < 5
    assert message["html"].count("i want an appointment") < 5
