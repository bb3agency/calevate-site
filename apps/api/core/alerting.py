"""One alert function with a normalized failure_stage (BACKEND-PATTERNS §8).

The point of the enum: "where in the pipeline did this die" must be answerable from
the alert alone, without reading code.

**NOT EVERY ALERT HAS TO REACH A PHONE, AND THAT IS D-591.** For as long as this file
had a delivery path it mailed EVERY code, so four ordinary deploys' `signal_received`, a
visitor's browser extension tripping `csp_violation` and twenty-six observations of one
already-diagnosed `fx_rate_stale` arrived looking exactly like the one operational failure
in the same evening that was worth reading. The throttling was never the defect — the
bounds below work — the defect was treating every code as equally worth an email. Three
things now stand between `alert()` and a message:

1. **A SEVERITY** (`core/alarm_severity.py`), mandatory for every code and checked in both
   directions by `scripts/check_alarm_wiring.py`. Only `page` mails. `attention` and
   `record` are recorded and read on `/admin/ops/alerts`, which is what the founder asked
   for in those words: *"failures in admin panel only"*.
2. **THE ONSET TRANSITION** (`core/alert_records.py`). Even a `page` mails on the
   occurrence that OPENS an episode and not on the ones that continue it, so an ongoing
   condition is one message however long it lasts. It fails OPEN: if the database cannot
   say whether this is new, the mail goes.
3. **A CLEAR NOTICE** (`workers/alerts.sweep_alert_clears`), because a condition ending is
   worth one line too, and because an episode that never closes could never mail again.

**An alert has to reach a person.** OPERATIONS §4 promises "alerts (WhatsApp/email to
Sri)" and §8 makes "alerts firing to Sri's phone" a pre-launch gate. Until this file
grew a delivery path, `alert()` wrote an ERROR log line and stopped — so an exhausted
outbound webhook, an unkeyable engine payload, a stalled pipeline and a bad payment
signature all fired into a log nobody reads at 3am. The log line is still emitted
FIRST and unconditionally: it is the durable record, and delivery is best-effort on
top of it.

WHAT RUNS INLINE, AND WHAT DOES NOT. `alert()` is called from request handlers —
including `apps/voice-runtime`, whose entire ack budget is 500ms (hard rule 3) — from
ARQ workers, from the global exception handler, and from a SIGTERM handler. Inline it
therefore does only three things that cannot block: a log record, a dict lookup under
a non-blocking lock, and `put_nowait` on a bounded queue. Everything with an I/O
timeout attached — `SmtpTransport` waits up to 15 seconds for a socket — happens on a
single daemon thread. A blocking SMTP call inside a webhook handler would mean the
alerting system causing the outage it exists to report.

WHY NOT THE OUTBOX. Every other side effect in this repo goes through the
transactional outbox (BACKEND-PATTERNS §4), and this one deliberately does not: the
alarms that matter most are `outbox_dead_letter`, `postcall_pipeline_stalled` and
`outbox_queue_unreachable` — "the thing that delivers work is broken". An alert routed
through the broken component is an alert nobody gets. (Those three are the codes
`dispatcher.dispatch_outbox` and `reliability/service.py` really pass. This sentence used
to name `outbox_dispatch_exhausted`, `pipeline_stalled` and `enqueue_failed`, none of
which any call site emits — the D-412 defect one level below the stage enum, and the
reason the enum is now guarded rather than proof-read.) This path touches no database,
and the one Redis call it makes CAN ONLY SUPPRESS — see the next paragraph — so it still
survives the failures it reports. The cost is honest and bounded: a process that dies
with alerts queued loses those SENDS, never the log lines.

THE BOUNDS ARE PER SERVICE, NOT PER PROCESS (D-160). This module's globals were the
whole story while every service ran one process, and `compose.prod.yml` has run
voice-runtime with `--workers=4` since D-55 answered the 500ms ack budget — so four
processes kept four windows and, worse, four token buckets, quietly making a
deliberate 20/hour bound into 80/hour. `core/alert_admission.py` moves the real
decision into one atomic Redis script keyed by service, and the globals below stay as
a per-process PRE-FILTER whose job is now only to keep one process from flooding its
own bounded queue. **The shared gate fails OPEN, absolutely**: unreachable, slow or
unreadable Redis all return "send". A cache outage therefore costs deduplication and
never delivery, which leaves the paragraph above true — the alert path cannot be
silenced by the infrastructure it exists to report on.

DEDUPLICATION AND RATE LIMITING are part of "reaches a human" — an inbox with 4,000
copies of one bad deploy is the same as no alert at all. Two bounds, both taken from
the established shape rather than invented:

* **Per-fingerprint repeat suppression**, the analogue of Alertmanager's
  `repeat_interval`: an alert is identified by a fingerprint (there, a hash of the
  label set; here `stage:code`), the first occurrence notifies immediately, and
  repeats inside the window are counted rather than sent — the count then rides the
  next delivery, so "still broken, 199 times" never reads as "happened once".
  Alertmanager's own default is 4h with `group_wait` 30s of batching in front; we use
  15 minutes and no batching, because there is ONE operator with no incident console
  to check, so the first signal must be immediate and staleness is the bigger risk.
  (https://prometheus.io/docs/alerting/latest/configuration/ — route `group_wait` 30s,
  `group_interval` 5m, `repeat_interval` 4h; PagerDuty's Events API v2 does the same
  thing with a caller-supplied `dedup_key`, which is why every alert here carries a
  stable code rather than a formatted string:
  https://developer.pagerduty.com/docs/events-api-v2/trigger-events/)
* **A global token bucket**, because dedupe alone does not survive a bad deploy: 500
  distinct codes are 500 distinct fingerprints. Bucket = `ALERT_BURST` tokens refilled
  at `ALERT_BUDGET_PER_HOUR`. What the bucket drops is counted AND NAMED on the next
  delivery, so the toll is visible instead of silent.

  Naming it is not a nicety. The bucket is one shared resource and the codes drawing on
  it are not equally important: `webhook_source_rejected` and
  `razorpay_webhook_bad_signature` fire from anywhere on the internet with no credential,
  while `postcall_pipeline_stalled` is the alarm the whole system exists to raise. A
  stranger cannot silence the second — dedupe means their repeats are free, so they
  cost at most one token per code per window — but they CAN empty the burst at a moment
  of their choosing, and the refill is one token every three minutes. "12 other alerts
  were dropped" left the operator with no way to know which; the codes ride along now,
  so a dropped `postcall_pipeline_stalled` is a thing they read rather than a thing
  they infer.

Metrics are NAMED DOMAIN RECORDERS, not ad-hoc counters — the recorder names become
the SLO rule vocabulary (OPERATIONS §4), so adding one is a deliberate act.
"""

from __future__ import annotations

import atexit
import queue
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Literal

from apps.api.core.alarm_severity import (
    Severity,
    is_emailed,
    mail_at_most_every,
    repeat_while_open,
    severity_of,
)
from apps.api.core.logging import get_logger, safe_extra

if TYPE_CHECKING:  # `alert_records` imports psycopg; keep it off the ack path's imports.
    from apps.api.core.alert_email import AlertEmail
    from apps.api.core.alert_records import RecordOutcome

log = get_logger("whyb.alert")
metrics_log = get_logger("whyb.metric")

FailureStage = Literal[
    "ROUTE_HANDLER",
    "CORE_LOGIC",
    # THERE IS NO QUEUE_ENQUEUE, AND ITS ABSENCE IS THE POINT (D-412). It sat here and in
    # BACKEND-PATTERNS §8's published list from the day this taxonomy landed, and nothing
    # ever passed it. An enqueue failure is stamped by the component that OWNS the enqueue,
    # which is what makes it actionable: `dispatcher.dispatch_outbox` alerts
    # OUTBOX_DISPATCH/`outbox_queue_unreachable` (the queue is unreachable and the batch
    # went back on the shelf). A second stage for the same event would split one alarm
    # across two labels for no gain. §8 published this stage to operators, so what it really was is
    # a promise of an alarm that could not fire — worse than a missing one, because an
    # operator concludes from the silence that the leg it names is healthy.
    # `scripts/check_wiring.unemittable_alarm_stages` refuses the next one.
    "OUTBOX_DISPATCH",
    "WORKER_DELIVERY",
    "WORKER_TERMINAL",
    "WORKER_STALL",
    "PROCESS_RESTART",
    # Not an application stage either: it happened in a VISITOR'S BROWSER and reached us
    # only because the browser was told to tell us (D-541). The Content-Security-Policy
    # collector is the whole of it — `apps/api/security/routes.py` — and the stage exists
    # for `HOST_BACKUP`'s reason rather than to be tidy: an operator reads the stage first
    # (`runbooks/alarm-index.md`), and `ROUTE_HANDLER` on a CSP violation would tell them
    # a handler refused something of ours when what actually happened is that a browser
    # refused a subresource on a page of ours. The wrong half of the system to start
    # looking in.
    "BROWSER_RUNTIME",
    # Not an application stage: the host-side backup chain (`scripts/backup/notify.sh`)
    # emits it from outside Python entirely, so nothing here calls `alert()` with it.
    # It is a member because the alternative was worse — the backup work found no stage
    # that described "the nightly base backup did not run" and refused to mislabel it as
    # WORKER_TERMINAL to make it fit. A wrong stage on the one alarm that says the
    # database is unrecoverable is the wrong place to be tidy.
    "HOST_BACKUP",
]


#: The codes `alert()` raised inside the current alert scope, or None outside one. A LIST
#: rather than a counter in the variable itself so that a task the job spawns — which runs
#: on a COPY of the context — still appends to the one object the scope's owner reads.
_alert_scope: ContextVar[list[str] | None] = ContextVar("whyb_alert_scope", default=None)


@contextmanager
def alert_scope() -> Iterator[list[str]]:
    """Collect the codes `alert()` raises inside this block. The worker's job wrapper
    (`apps/workers/job_failure.alert_unreported_failure`) uses it to tell a job that
    reported its own failure from one that died silently."""
    raised: list[str] = []
    token = _alert_scope.set(raised)
    try:
        yield raised
    finally:
        _alert_scope.reset(token)


def alert(
    stage: FailureStage,
    code: str,
    *,
    detail: str | None = None,
    episode: str | None = None,
    **ids: str,
) -> None:
    """Fire the alert path. `detail` must be a message we authored — never a payload.

    Returns as soon as the log record is written and the notice is queued. Never
    raises: this is called from an exception handler and from a signal handler, and
    failing on top of the failure being reported helps nobody.

    THE SEVERITY IS LOOKED UP, NOT PASSED. A call site that could choose its own loudness
    would be a call site that can quietly demote an alarm, and nobody reviewing that diff
    would see the alarm index change. `core/alarm_severity.ALARM_SEVERITY` is the one
    place the decision is made and `scripts/check_alarm_wiring.py` refuses a code that is
    missing from it — so adding an alarm forces the choice, in a file whose whole content
    is those choices side by side. Unknown codes default to `page`: loud, not closed.

    `episode` splits ONE code into independent conditions — `ai_provider_degraded` for
    copilot/google and for embeddings/azure_openai are two outages with two onsets and two
    clears. It extends the fingerprint (`stage:code:episode`) everywhere the fingerprint is
    the key: suppression, the shared window and the `platform_alerts` episode. It must be
    a value of OURS from a small closed set; it is never redacted because it is never data.
    """
    severity = severity_of(code)
    scope = _alert_scope.get()
    if scope is not None:
        scope.append(code)
    log.error(
        "alert",
        extra={
            "failure_stage": stage,
            "code": code,
            "severity": severity,
            "detail": detail,
            **ids,
        },
    )
    try:
        _dispatch(stage, code, severity, detail, ids, episode)
    except Exception as exc:
        log.error("alert_dispatch_failed", extra={"code": code, "error": type(exc).__name__})


# --- Delivery -----------------------------------------------------------------

# Per-fingerprint repeat suppression (Alertmanager's `repeat_interval`, tightened —
# see the module docstring for why 15 minutes and not 4 hours).
#
# SINCE D-591 THIS IS THE *RECORDING* CADENCE AND NOT THE EMAIL CADENCE, and the
# distinction is the whole fix for the 26-message thread. Every fifteen minutes an
# ongoing fingerprint flushes one notice to the delivery thread carrying the count of
# everything suppressed since the last one, which keeps `/admin/ops/alerts` current and
# keeps the queue bounded at one notice per code per window. Whether that notice becomes
# an EMAIL is then a separate question with a different answer: only a `page`, and only
# on the occurrence that OPENS the episode (`core/alert_records.py`).
ALERT_REPEAT_INTERVAL_S = 900.0
# How long a fingerprint must stay QUIET before `workers/alerts.sweep_alert_clears` calls
# the episode over. Four flush windows: an ongoing condition refreshes `last_seen_at`
# every fifteen minutes, so an hour of silence is four missed refreshes and not a jitter.
# Closing the episode is what lets the SAME condition mail again when it genuinely
# recurs — without it, one onset would silence a code forever.
ALERT_CLEAR_AFTER_S = 3600.0
# The global bound, and SINCE D-591 IT APPLIES ONLY TO CODES THAT CAN MAIL. It is drawn
# against a phone's attention, and a code that never reaches a phone is not spending that
# — while leaving `record` and `attention` on the same bucket had a real cost this file
# already names: `webhook_source_rejected` and `razorpay_webhook_bad_signature` fire from
# anywhere on the internet with no credential, so a stranger could empty the burst at a
# moment of their choosing. The bucket gates the MAIL only: a `page` it refuses is still
# recorded on the console (`AlertNotice.mail_allowed`). Both are `record`
# today, and both are now bounded by the per-fingerprint window alone — one notice per
# code per fifteen minutes, 224 codes, which is a hard ceiling the queue can absorb.
ALERT_BURST = 6
ALERT_BUDGET_PER_HOUR = 20.0
# Bounded on purpose: an unbounded queue in front of a 15-second SMTP timeout is a
# memory leak with a delay fuse. Overflow is counted and logged, never awaited.
ALERT_QUEUE_MAX = 256
# One retry, on the delivery thread, for the blip case (a refused TCP connection, a
# greylisting 4xx). Longer than this belongs to the operator, not to a daemon thread.
DELIVERY_RETRY_DELAY_S = 5.0
# How many DISTINCT dropped codes the next delivery names before it stops listing them.
# Bounded because the state it feeds is a module global and the thing that fills it is a
# storm: an unbounded dict here would be the memory leak the queue cap already refuses.
# Twelve is more codes than one message can usefully carry on a phone, and the total
# count is reported whether or not every code fits.
ALERT_DROPPED_CODES_MAX = 12


@dataclass(frozen=True)
class AlertNotice:
    """What the delivery thread needs, captured at fire time. Frozen because it
    crosses a thread boundary and the caller has already moved on."""

    stage: FailureStage
    code: str
    #: From `core/alarm_severity.py`, resolved at fire time so a re-classification cannot
    #: rewrite what a notice already in the queue was.
    severity: Severity
    detail: str | None
    ids: dict[str, str]
    suppressed: int
    rate_limited: int
    #: (code, occurrences) for what the bucket refused since the last delivery, most
    #: frequent first. A tuple because this crosses a thread boundary frozen.
    rate_limited_codes: tuple[tuple[str, int], ...] = ()
    #: False when the token bucket refused this `page`: the notice is RECORDED on the
    #: console and not mailed. Its code is named in the next mail's `dropped:` line.
    mail_allowed: bool = True
    #: See `alert(episode=...)`.
    episode: str | None = None
    #: Set by `_handle` on a REPEAT_WHILE_OPEN reminder, so the mail says it is one.
    reminder: bool = False
    #: A recovery report from `resolve_alert`, not an occurrence: close the episode.
    resolve: bool = False

    @property
    def fingerprint(self) -> str:
        base = f"{self.stage}:{self.code}"
        return base if self.episode is None else f"{base}:{self.episode}"


#: Bound on `_mail_refused`, for `ALERT_DROPPED_CODES_MAX`'s reason: it is a module global
#: filled by a storm. Past it a refused fingerprint simply waits out its window.
_MAIL_REFUSED_MAX = 1024

_service = "api"
_state_lock = threading.Lock()
_last_sent: dict[str, float] = {}
_suppressed: dict[str, int] = {}
_rate_limited = 0
_rate_limited_codes: dict[str, int] = {}
#: Fingerprints recorded inside their window WITHOUT a mail because the bucket was empty.
_mail_refused: set[str] = set()
_tokens = float(ALERT_BURST)
_tokens_refilled_at = 0.0
_queue: queue.Queue[AlertNotice | None] = queue.Queue(maxsize=ALERT_QUEUE_MAX)
_worker: threading.Thread | None = None
_worker_lock = threading.Lock()
# Re-entrancy is per-thread: the delivery thread must be able to swallow an alert
# raised by the transport it is calling, while other threads keep alerting normally.
_local = threading.local()
_unconfigured_warned = False


def _now() -> float:
    """Monotonic, and a function so tests can hold the clock still."""
    return time.monotonic()


def configure_alerts(*, service: str) -> None:
    """Name the process in every alert. Called from `init_observability`, which is the
    one place that already knows whether it is `api`, `voice-runtime` or `workers` —
    and "which process" is the first question an operator asks at 3am."""
    global _service
    _service = service


def _recipient() -> str | None:
    from apps.api.core.settings import get_settings

    return get_settings().alerts_email or None


def _dispatch(
    stage: FailureStage,
    code: str,
    severity: Severity,
    detail: str | None,
    ids: dict[str, str],
    episode: str | None = None,
) -> None:
    """Admit, then queue. NOTHING here decides whether an email is sent.

    THE UNCONFIGURED-RECIPIENT CHECK IS GONE FROM THIS PATH (D-591) and the reason is the
    new half of the job. It used to return early when `alerts_email` was unset, which was
    right while the only outcome was a mail; now a notice also becomes a row on
    `/admin/ops/alerts`, and a deployment with no alert mailbox is exactly the one whose
    operator needs the console. The warning still fires once, from the delivery thread,
    where the recipient is read.
    """
    if getattr(_local, "delivering", False):
        # Reached from inside the delivery path. The log line above already happened;
        # queueing here is how a broken transport becomes an infinite loop.
        return
    fingerprint = f"{stage}:{code}" if episode is None else f"{stage}:{code}:{episode}"
    verdict = _admit(fingerprint, code, severity)
    if verdict is None:
        return
    suppressed, rate_limited, rate_limited_codes, mail_allowed = verdict
    _enqueue(
        AlertNotice(
            stage=stage,
            code=code,
            severity=severity,
            detail=detail,
            ids=dict(ids),
            suppressed=suppressed,
            rate_limited=rate_limited,
            rate_limited_codes=rate_limited_codes,
            mail_allowed=mail_allowed,
            episode=episode,
        )
    )


def _enqueue(notice: AlertNotice) -> None:
    try:
        _queue.put_nowait(notice)
    except queue.Full:
        # The alarm is not lost — the ERROR log line is already written. What is lost
        # is this SEND, and that fact is itself logged rather than swallowed.
        log.error("alert_queue_overflow", extra={"code": notice.code, "depth": ALERT_QUEUE_MAX})
        return
    _ensure_worker()


def resolve_alert(stage: FailureStage, code: str, *, episode: str | None = None) -> None:
    """The condition behind this alarm has RECOVERED: close its episode and say so once.

    For a caller that can observe recovery directly (`core/provider_health.py` sees the
    provider answer again). Without this the episode waits out the sweep's hour of
    silence, which is an hour of a stale "still broken" on the console and a relapse
    inside that hour that never mails. Inline-safe for `alert()`'s reasons: it only
    queues, and the database close and the clear mail happen on the delivery thread. The
    clear mail goes only if the episode's onset was mailed, as with the sweep. Never raises.
    """
    if getattr(_local, "delivering", False):
        return
    try:
        _enqueue(
            AlertNotice(
                stage=stage,
                code=code,
                severity=severity_of(code),
                detail=None,
                ids={},
                suppressed=0,
                rate_limited=0,
                episode=episode,
                resolve=True,
            )
        )
    except Exception as exc:
        log.error("alert_resolve_failed", extra={"code": code, "error": type(exc).__name__})


def _warn_unconfigured_once() -> None:
    global _unconfigured_warned
    if _unconfigured_warned:
        return
    _unconfigured_warned = True
    log.warning("alert_delivery_unconfigured", extra={"service": _service})


def _admit(
    fingerprint: str, code: str, severity: Severity
) -> tuple[int, int, tuple[tuple[str, int], ...], bool] | None:
    """The two bounds. Returns (suppressed, rate_limited, dropped_codes, mail_allowed), or
    None when there is nothing new to record.

    THE TOKEN BUCKET IS ASKED ONLY OF CODES THAT CAN MAIL (D-591) — see `ALERT_BURST`.
    The per-fingerprint window is asked of everything, because it is what keeps the
    bounded queue bounded, and what it withholds is COUNTED rather than lost: the
    suppressed total rides the next flush into `platform_alerts.occurrences`, so a
    console row reads "2,140 times" even though the delivery thread saw four notices.

    The lock is taken NON-BLOCKING on purpose. `apps/api/core/bootstrap.py` installs a
    SIGTERM handler that calls `alert()`, and a signal handler runs on the main thread
    — which may be the thread already inside this function. Blocking there would
    deadlock the process during a drain. An un-deduplicated send is the deliberate
    trade: at most one extra message, and only for an alert that arrived during a
    signal.
    """
    global _rate_limited
    if not _state_lock.acquire(blocking=False):
        return (0, 0, (), True)
    try:
        now = _now()
        last = _last_sent.get(fingerprint)
        in_window = last is not None and now - last < ALERT_REPEAT_INTERVAL_S
        # A fingerprint the bucket refused keeps asking for a token on each occurrence,
        # so a page that was recorded-but-not-mailed mails as soon as a token returns
        # rather than a whole window later.
        if in_window and fingerprint not in _mail_refused:
            _suppressed[fingerprint] = _suppressed.get(fingerprint, 0) + 1
            return None
        mail_allowed = True
        if is_emailed(severity) and not _take_token(now):
            _rate_limited += 1
            # Named, not just counted — and only up to the cap, so a storm of distinct
            # codes cannot grow this dict without bound. Once the cap is reached the
            # already-named codes keep counting; the total above covers the rest.
            if code in _rate_limited_codes or len(_rate_limited_codes) < ALERT_DROPPED_CODES_MAX:
                _rate_limited_codes[code] = _rate_limited_codes.get(code, 0) + 1
            if in_window:
                # Already recorded this window. Counted for the row as well as for the
                # dropped-codes report, so `platform_alerts.occurrences` stays whole.
                _suppressed[fingerprint] = _suppressed.get(fingerprint, 0) + 1
                return None
            # THE BUCKET GATES THE MAIL, NEVER THE RECORD. Dropping the notice here would
            # leave a `page` that lost the race for a token off `/admin/ops/alerts` too, so
            # in a storm the console would show the six codes that mailed and nothing of
            # the rest — "every alarm is a row" (D-591) broken exactly when it matters.
            mail_allowed = False
            if len(_mail_refused) < _MAIL_REFUSED_MAX:
                _mail_refused.add(fingerprint)
        else:
            _mail_refused.discard(fingerprint)
        _last_sent[fingerprint] = now
        suppressed = _suppressed.pop(fingerprint, 0)
        if not mail_allowed or not is_emailed(severity):
            # The dropped-codes report rides a notice that WILL be mailed, because the
            # mail body is the only place it is printed; a record-only notice would
            # consume it and print it nowhere.
            return (suppressed, 0, (), mail_allowed)
        rate_limited, _rate_limited = _rate_limited, 0
        dropped = tuple(sorted(_rate_limited_codes.items(), key=lambda item: (-item[1], item[0])))
        _rate_limited_codes.clear()
        return (suppressed, rate_limited, dropped, True)
    finally:
        _state_lock.release()


def _take_token(now: float) -> bool:
    global _tokens, _tokens_refilled_at
    if _tokens_refilled_at == 0.0:
        _tokens_refilled_at = now
    _tokens = min(
        float(ALERT_BURST),
        _tokens + (now - _tokens_refilled_at) * (ALERT_BUDGET_PER_HOUR / 3600.0),
    )
    _tokens_refilled_at = now
    if _tokens < 1.0:
        return False
    _tokens -= 1.0
    return True


def _forget(fingerprint: str) -> None:
    """Undo the suppression stamp after a delivery that never landed.

    The window means "a human has been told". A transport that returned False told
    nobody, so keeping the stamp would let one SMTP blip silence an alarm for the whole
    window. Best-effort under the same non-blocking lock, for the same reason.

    BOTH HALVES, since D-160. Clearing only the local dict would leave the SHARED marker
    standing for the rest of the window — and that is worse than the bug this function
    was written for, because the shared marker silences every OTHER worker too. Called
    on the delivery thread, so the Redis half is affordable here.
    """
    from apps.api.core.alert_admission import forget as forget_shared

    forget_shared(service=_service, fingerprint=fingerprint)
    if not _state_lock.acquire(blocking=False):
        return
    try:
        _last_sent.pop(fingerprint, None)
    finally:
        _state_lock.release()


def _ensure_worker() -> None:
    global _worker
    worker = _worker
    if worker is not None and worker.is_alive():
        return
    if not _worker_lock.acquire(blocking=False):
        return  # another thread is starting it; the notice is already queued
    try:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_drain, name="whyb-alerts", daemon=True)
            _worker.start()
    finally:
        _worker_lock.release()


def _admit_shared(notice: AlertNotice) -> AlertNotice | None:
    """The cross-process half of admission. None means another worker already sent it.

    RUNS ON THE DELIVERY THREAD, which is the only place it may: `_admit` above is
    reached from a SIGTERM handler and from voice-runtime's 500ms ack path, so it must
    stay pure memory. Here a bounded network call is affordable — nothing waits on this
    thread except `flush_alerts`, which has its own deadline.

    The counts are ADDED to what the local pre-filter already gathered, so a message
    reports every occurrence withheld across the whole service rather than the fraction
    this particular worker happened to receive.
    """
    from apps.api.core.alert_admission import admit

    verdict = admit(
        service=_service,
        fingerprint=notice.fingerprint,
        window_s=ALERT_REPEAT_INTERVAL_S,
        burst=ALERT_BURST,
        budget_per_hour=ALERT_BUDGET_PER_HOUR,
    )
    if not verdict.admitted:
        # Not an error and not a loss: the ERROR log line was written by `alert()`, and
        # a sibling process is telling this human the same thing right now.
        log.info("alert_suppressed_by_sibling", extra={"code": notice.code})
        return None
    if verdict.suppressed or verdict.rate_limited:
        return replace(
            notice,
            suppressed=notice.suppressed + verdict.suppressed,
            rate_limited=notice.rate_limited + verdict.rate_limited,
        )
    return notice


def _drain() -> None:
    while True:
        notice = _queue.get()
        # Read before the try: an exception must still be able to name the alert it
        # lost, and `None` is the shutdown sentinel rather than a notice.
        code = "shutdown" if notice is None else notice.code
        try:
            if notice is None:
                return
            _handle(notice)
        except Exception as exc:
            log.error(
                "alert_delivery_crashed",
                extra={"code": code, "error": type(exc).__name__},
            )
        finally:
            _queue.task_done()


def _handle(notice: AlertNotice) -> None:
    """Record the episode, then mail it if it is both LOUD and NEW. Delivery thread only.

    THE ORDER IS THE DESIGN. Recording comes first because the record is what answers
    "is this condition already known" — `record()` returns `opened=True` only for the
    occurrence that opened the episode, which is the onset transition D-591 replaced the
    repeat window with. Recording first also means a `page` whose transport then fails is
    already on `/admin/ops/alerts` with `emailed = false`, which is the row an operator
    most needs and the one a mail-first order would never write.

    THE CROSS-PROCESS GATE IS ASKED ONLY OF MAILS. `_admit_shared` exists so four
    voice-runtime workers do not send four copies of one alarm; it has nothing to say
    about recording, because the upsert SUMS across processes by construction and a
    notice dropped there would be occurrences silently missing from the count. So a
    `record`/`attention` notice goes straight to the row.

    FAIL OPEN, ABSOLUTELY, and this is the sentence that keeps the module docstring true:
    `outcome is None` means the database could not tell us whether this is new, and a
    `page` is sent on that. The only thing this path may do is SUPPRESS A REPEAT.
    """
    if notice.resolve:
        _handle_resolve(notice)
        return
    outcome = _record_alert(notice)
    if not is_emailed(notice.severity):
        return
    if not notice.mail_allowed:
        log.info("alert_email_rate_limited", extra={"code": notice.code})
        return
    if outcome is not None and not outcome.opened and outcome.already_emailed:
        repeat = repeat_while_open(notice.code)
        if (
            repeat is not None
            and outcome.emailed_age_s is not None
            and outcome.emailed_age_s >= repeat
        ):
            # REPEAT WHILE OPEN (`alarm_severity.REPEAT_WHILE_OPEN_S`): still broken, and
            # the last reminder is old enough. Same path as an onset from here on, so the
            # shared gate still stops four workers sending four reminders.
            notice = replace(notice, reminder=True)
            if _admit_shared(notice) is None:
                return
            if _deliver(notice, outcome):
                from apps.api.core.alert_records import mark_emailed

                mark_emailed(outcome.alert_id)
            return
        # The condition is already open AND somebody has already been told. This is the
        # 26-message thread. `already_emailed` is in that condition rather than assumed:
        # an episode opened by a `page` whose transport then failed twice is an alarm
        # nobody has heard of, and withholding its next occurrence would let one SMTP blip
        # swallow the incident — the exact property `_forget` exists to protect.
        log.info(
            "alert_email_withheld_ongoing",
            extra={"code": notice.code, "severity": notice.severity},
        )
        return
    if _mailed_lately(notice):
        return
    if _admit_shared(notice) is None:
        return
    if _deliver(notice, outcome) and outcome is not None:
        from apps.api.core.alert_records import mark_emailed

        mark_emailed(outcome.alert_id)


def _mailed_lately(notice: AlertNotice) -> bool:
    """A new episode of a code `alarm_severity.MAIL_AT_MOST_EVERY_S` caps, inside its gap."""
    cap = mail_at_most_every(notice.code)
    if cap is None:
        return False
    from apps.api.core.alert_records import last_mailed_age_s

    age = last_mailed_age_s(notice.fingerprint)
    if age is None or age >= cap:
        return False
    log.info("alert_email_withheld_capped", extra={"code": notice.code})
    return True


def _handle_resolve(notice: AlertNotice) -> None:
    """Close the episode a recovery was reported for; mail the clear if its onset mailed.

    Both suppression stamps are dropped too: a relapse after a recovery is a new onset,
    and the 15-minute window left behind by the old episode would otherwise hold its
    first notice back.
    """
    from apps.api.core.alert_email import compose_clear
    from apps.api.core.alert_records import close_open
    from apps.api.core.settings import get_settings

    _forget(notice.fingerprint)
    closed = close_open(notice.fingerprint)
    if closed is None or not closed.emailed:
        return
    recipient = _recipient()
    if recipient is None:
        _warn_unconfigured_once()
        return
    message = compose_clear(
        closed, app_env=get_settings().app_env, status="the condition reported recovery"
    )
    _local.delivering = True
    try:
        from apps.api.core.transport import EmailPurpose, get_transport

        if get_transport(EmailPurpose.OPERATOR).send(
            to=recipient, subject=message.subject, body=message.text, html=message.html
        ):
            log.info("alert_clear_delivered", extra={"code": notice.code})
        else:
            log.warning("alert_clear_notice_failed", extra={"code": notice.code})
    finally:
        _local.delivering = False


def _record_alert(notice: AlertNotice) -> RecordOutcome | None:
    """One row per episode, best effort. Imported here for `_deliver`'s reason.

    `apps/voice-runtime` imports this module and may not hold `apps.workers`
    (tests/voice_runtime_import_surface_test.py, hard rule 3), and nothing on the 500ms
    ack path has any business importing psycopg at module scope.
    """
    from apps.api.core.alert_records import record

    return record(
        stage=notice.stage,
        code=notice.code,
        severity=notice.severity,
        service=_service,
        detail=notice.detail,
        ids=notice.ids,
        # +1 for this occurrence: `suppressed` counts only the ones withheld since the
        # last flush, and the flush itself is an occurrence too.
        occurrences=notice.suppressed + 1,
        fingerprint=notice.fingerprint,
    )


def _deliver(notice: AlertNotice, outcome: RecordOutcome | None = None) -> bool:
    """Send one alert email. Returns whether it landed. Runs ONLY on the delivery thread.

    The transport import is here rather than at module scope for two reasons that
    happen to agree: `apps/voice-runtime` imports this module and is forbidden to hold
    `apps.workers` (tests/voice_runtime_import_surface_test.py, hard rule 3), and
    `smtplib` has no business being on the ack path's import graph. One transport, the
    same one hot-lead notifications use — a second delivery mechanism would be a second
    thing to configure and a second thing to be broken.
    """
    recipient = _recipient()
    if recipient is None:
        # No mailbox configured. Said once, HERE rather than in `_dispatch`, because since
        # D-591 the notice still became a console row and only the email is missing.
        _warn_unconfigured_once()
        return False
    _local.delivering = True
    try:
        from apps.api.core.transport import EmailPurpose, get_transport

        transport = get_transport(EmailPurpose.OPERATOR)
        try:
            message = _compose(notice, outcome)
        except Exception as exc:
            # The designed mail reads the alarm index and renders HTML; neither may cost
            # the page itself, so a mail that cannot be designed goes out as bare facts.
            log.error(
                "alert_compose_failed",
                extra={"code": notice.code, "error": type(exc).__name__},
            )
            message = _bare(notice)
        for attempt in (1, 2):
            if transport.send(
                to=recipient, subject=message.subject, body=message.text, html=message.html
            ):
                log.info(
                    "alert_delivered",
                    extra={"code": notice.code, "transport": transport.name, "attempts": attempt},
                )
                return True
            if attempt == 1 and DELIVERY_RETRY_DELAY_S:
                time.sleep(DELIVERY_RETRY_DELAY_S)
        log.error(
            "alert_delivery_failed",
            extra={
                "code": notice.code,
                "failure_stage": notice.stage,
                "transport": transport.name,
            },
        )
        _forget(notice.fingerprint)
        return False
    finally:
        _local.delivering = False


def _bare(notice: AlertNotice) -> AlertEmail:
    """The alarm's code, stage, service and redacted detail, with no layout and no guide."""
    from html import escape

    from apps.api.core.alert_email import AlertEmail
    from apps.api.core.brand import PRODUCT
    from apps.api.core.logging import redact_mapping

    detail = str(redact_mapping({"detail": notice.detail or ""})["detail"])
    subject = f"[{PRODUCT} {notice.severity}] {notice.code} ({_service})"
    text = f"{notice.code} at {notice.stage} on {_service}\n\n{detail}\n"
    return AlertEmail(subject=subject, text=text, html=f"<pre>{escape(text)}</pre>")


def _compose(notice: AlertNotice, outcome: RecordOutcome | None) -> AlertEmail:
    """The mail for this notice (`core/alert_email`), with the episode the row reports."""
    from datetime import UTC, datetime

    from apps.api.core.alert_email import EpisodeView, compose_alert
    from apps.api.core.settings import get_settings

    episode = None
    if (
        outcome is not None
        and outcome.first_seen_at is not None
        and outcome.last_seen_at is not None
        and outcome.occurrences is not None
    ):
        episode = EpisodeView(
            first_seen_at=outcome.first_seen_at,
            last_seen_at=outcome.last_seen_at,
            occurrences=outcome.occurrences,
        )
    return compose_alert(
        notice,
        service=_service,
        app_env=get_settings().app_env,
        episode=episode,
        now=datetime.now(UTC),
        repeat_window_s=ALERT_REPEAT_INTERVAL_S,
        rate_budget_per_hour=ALERT_BUDGET_PER_HOUR,
        reminder_every_s=repeat_while_open(notice.code),
    )


def flush_alerts(timeout: float = 5.0) -> bool:
    """Wait for queued alerts to be delivered. Returns whether the queue emptied.

    `Queue.join()` with a deadline — the shutdown hook must not hang a drain, and a
    test must not sleep on a guess.
    """
    with _queue.all_tasks_done:
        return bool(_queue.all_tasks_done.wait_for(lambda: _queue.unfinished_tasks == 0, timeout))


def reset_alerts() -> None:
    """Test seam: forget the suppression window, the bucket and the counters. The
    delivery thread is left running — it is a daemon holding no state between notices,
    and stopping it would race a test that is already inside one."""
    global _rate_limited, _tokens, _tokens_refilled_at, _unconfigured_warned
    from apps.api.core.alert_admission import reset_admission
    from apps.api.core.alert_records import forget_all

    flush_alerts(timeout=5.0)
    # The THIRD piece of admission state since D-591: the open EPISODE, which decides
    # whether a `page` is an onset or a repeat. Leaving it would make a test's first
    # alert silently a continuation of the previous test's.
    forget_all()
    # The shared half too, or a test that resets alerting still inherits the previous
    # test's window from Redis and watches its alert vanish for reasons nothing in the
    # test file explains.
    reset_admission(service=_service)
    with _state_lock:
        _last_sent.clear()
        _suppressed.clear()
        _rate_limited_codes.clear()
        _mail_refused.clear()
        _rate_limited = 0
        _tokens = float(ALERT_BURST)
        _tokens_refilled_at = 0.0
    _unconfigured_warned = False


@atexit.register
def _flush_on_exit() -> None:
    """A queued alert on a process that is shutting down is usually the MOST important
    one — `signal_received` and `unhandled_exception` both alert on the way out. Short
    deadline: a drain that hangs on SMTP is worse than a lost send."""
    flush_alerts(timeout=DELIVERY_RETRY_DELAY_S + 2.0)


# --- Named metric recorders ---------------------------------------------------
# One function per SLO-relevant quantity. Adding a recorder is how a new SLO gets
# a vocabulary; ad-hoc counters are not accepted (§8).
#
# **EVERY RECORDER BELOW IS A STRUCTURED LOG LINE AND NOTHING ELSE. THERE IS NO
# CONSUMER.** Said here, at the top of the section, because the shape reads like
# telemetry: `_record` looks like a counter, the names read like series and the kwargs
# read like labels. Nothing scrapes them. There is no `/metrics` endpoint, no Prometheus,
# no collector and therefore no alerting rule can be written over any of these numbers —
# `docs/DEPLOYMENT.md` §8 defers the metrics endpoint, and the blocker is a deploy
# decision, not code missing from this file. What a recorder buys today is a greppable
# line with a stable name and stable labels, which is the whole of its value and is worth
# having: `journalctl`/`grep metric=pipeline_lag_seconds` answers the question, and the
# NAMES are the vocabulary an exporter would export unchanged on the day one lands.
#
# THE CONSEQUENCE THAT MATTERS, AND IT IS A RULE: **no alarm may depend on a recorder.**
# A threshold over a counter nobody reads is a promised alarm that cannot fire, which is
# worse than an absent one. Every alarm in this repository therefore travels `alert()`
# above — the email path (D-49), the same relay `scripts/backup/notify.sh` and
# `scripts/host_alert` use from outside Python — and announces itself at the WRITE that
# crosses the line rather than over a rate. `billing/ai_quota._announce_platform_headroom`
# and `billing/caps.announce_cap_headroom` are both that shape, and they are the shape to
# copy. If you find yourself wanting `if record_x() > threshold`, the answer is an
# `alert()` at the producing write, not a consumer for this stream.


def _record(name: str, value: float, **labels: str) -> None:
    """One structured log line. Read the section comment above before adding a caller:
    this reaches a log and no metrics pipeline, and no alarm may be built on it."""
    metrics_log.info("metric", extra=safe_extra({"metric": name, "value": value, **labels}))


def record_webhook_ack_ms(ms: float, *, provider: str) -> None:
    """Hard rule 3's budget: voice-runtime must ack in < 500ms."""
    _record("webhook_ack_ms", ms, provider=provider)


def record_retrieval_ms(ms: float, *, provider: str, tier: str, cached: bool) -> None:
    """How long one knowledge retrieval took, in the port's own series (TRD §6).

    `cached` is a LABEL and not a second series. Two populations with different BUDGETS
    need two series, because a pooled percentile can hide a regression in one of them; here
    the hit and the miss are two paths to the same
    answer under one budget, and the number an operator wants is exactly the blend: what
    a question costs, given the hit rate this account actually has. The unblended halves
    are still readable by filtering the label; the blend would not be recoverable if
    these were split.
    """
    _record("retrieval_ms", ms, provider=provider, tier=tier, cached=str(cached).lower())


def record_webhook_replay_divergence(*, provider: str) -> None:
    """A settled transition re-delivered with DIFFERENT body bytes.

    The replay signal for an engine whose deliveries are UNSIGNED (the receiver's
    `verify_source` path). Such an engine authenticates nothing in the body,
    so a second delivery of one `{execution_id}:{raw_status}` whose bytes differ from the
    one we settled may be somebody composing payloads rather than a network echo.

    A COUNTER AND NOT AN ALERT, deliberately. `webhook_routes._claim_and_enqueue` argues
    the case for the inbox hash and it applies here unchanged: an engine that DOES retry
    can legitimately re-deliver one transition with a fuller body, and an alarm that fires
    on healthy traffic is one nobody reads when a real one arrives. What the endpoint must
    never do is act on the divergence either — the payload is a hint, the authenticated Get
    Execution is the truth — so this records and moves on.
    """
    _record("webhook_replay_divergence", 1, provider=provider)


def record_pipeline_lag(seconds: float, *, stage: str) -> None:
    """Post-call SLO: lead visible within 2 minutes of hangup (OPERATIONS §4)."""
    _record("pipeline_lag_seconds", seconds, stage=stage)


def record_speed_to_lead(seconds: float, *, outcome: str) -> None:
    """Web form submitted → outbound dial placed. FLOWS §4 step 4 targets < 60s.

    A RECORDER RATHER THAN THE `metrics_log` CALL IT REPLACED. `ingest/service.py` emitted
    this series by hand, which made it invisible to the vocabulary this section says is
    the SLO rule language — the one metric in the tree with a number in a document and no
    name in the code.
    """
    _record("speed_to_lead_seconds", seconds, outcome=outcome)


def record_dispatch_tick(seconds: float) -> None:
    """How long one campaign dispatch tick took, against its 30-second interval.

    Read beside `dispatch_tick_overrun`, which is the alarm for the same quantity: the
    counter is the trend and the alarm is the breach, and an operator asking "how close
    have we been running" needs the first.
    """
    _record("dispatch_tick_seconds", seconds)


def record_campaign_dials(*, dialled: int, blocked: int) -> None:
    """One tick's outcome: how many contacts were rung and how many the gate refused.

    `blocked` is a LABEL rather than a second series because the pair is only meaningful
    together — a tick with 0 dialled means nothing until you know whether 40 were blocked
    or there was simply nothing to do.
    """
    _record("campaign_dials", dialled, blocked=str(blocked))


def record_live_publish_failure(*, reason: str) -> None:
    """A change note (D-774) that did not reach Redis after its write committed.

    The write stands and nothing is retried: open browsers catch up on their next
    reconnect or safety poll. A run of these means live updates are degraded to polling
    across the platform, which is what an operator grepping for it needs to know.
    """
    _record("live_publish_failed", 1, reason=reason)


def record_outbox_lag(seconds: float) -> None:
    _record("outbox_lag_seconds", seconds)


def record_outbox_dlq_depth(depth: int) -> None:
    _record("outbox_dlq_depth", depth)


def record_inbox_lag(seconds: float) -> None:
    """The outbox's mirror image, on the side D-31 says is only a HINT.

    An inbox row sits at `enqueued` from the moment the receiver hands the work to arq
    until the job reports back. A rising oldest-`enqueued_at` therefore means the ingest
    job is not finishing — the exact failure the reconciliation poller exists to survive,
    and the one that is otherwise invisible because the poller quietly does the work and
    the inbox row is simply never revisited. `webhook_inbox_events.enqueued_at` was
    written and read by nothing at all before this recorder.
    """
    _record("inbox_lag_seconds", seconds)


def record_inbox_handling_ms(ms: float, *, provider: str) -> None:
    """End to end for ONE webhook: arrival (`created_at`) to `processed_at`.

    `record_webhook_ack_ms` measures what the CALLER waited for, which hard rule 3 caps
    at 500ms precisely because the real work is deferred. This measures the deferred
    half, so the two together say whether a fast ack is buying a fast pipeline or hiding
    a slow one.
    """
    _record("inbox_handling_ms", ms, provider=provider)


def record_extraction_failure(*, reason: str) -> None:
    _record("extraction_failures", 1, reason=reason)


def record_reconciliation_repair(*, kind: str) -> None:
    """A call the poller had to fix = a webhook we never got (D-31's whole point)."""
    _record("reconciliation_repairs", 1, kind=kind)


def record_reconciliation_listing_incomplete(*, reason: str) -> None:
    """A poll that could not promise it saw the whole window (D-31).

    Separate from `record_reconciliation_repair` on purpose: a repair is a call we FIXED,
    this is a stretch of the window we may never have looked at — the executions in it
    have no webhook, no repair and no metric of their own, so this counter is the only
    trace they leave. `reason` is the adapter's closed enum
    (`ListingIncompleteReason`), so it stays a stable label.
    """
    _record("reconciliation_listing_incomplete", 1, reason=reason)


def record_compliance_block(*, rule: str) -> None:
    _record("compliance_blocks", 1, rule=rule)


__all__ = [
    "ALERT_BUDGET_PER_HOUR",
    "ALERT_BURST",
    "ALERT_CLEAR_AFTER_S",
    "ALERT_DROPPED_CODES_MAX",
    "ALERT_QUEUE_MAX",
    "ALERT_REPEAT_INTERVAL_S",
    "AlertNotice",
    "FailureStage",
    "alert",
    "alert_scope",
    "configure_alerts",
    "flush_alerts",
    "record_campaign_dials",
    "record_compliance_block",
    "record_dispatch_tick",
    "record_extraction_failure",
    "record_inbox_handling_ms",
    "record_inbox_lag",
    "record_outbox_dlq_depth",
    "record_outbox_lag",
    "record_pipeline_lag",
    "record_reconciliation_listing_incomplete",
    "record_reconciliation_repair",
    "record_speed_to_lead",
    "record_webhook_ack_ms",
    "record_webhook_replay_divergence",
    "reset_alerts",
    "resolve_alert",
]
