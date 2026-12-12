"""The flows: sign in, sign out, reset, verify, enrol (D-170).

Everything below this module is a mechanism — a hash, a row, a counter, a code. This is
where they are composed into the six things a person actually does, and where the two
properties that cut across all of them are enforced:

  1. **Every identity-probing flow answers identically.** Same status, same body, same
     shape, and — because `hashing.verify_password_blocking` verifies a dummy hash for an
     unknown subject and `throttle.pseudo_subject` gives an unknown identifier a real
     counter — the same observable timing. See `subjects.py` for the reference
     implementation's `check-identifier` oracle that this exists to avoid.

  2. **Every flow refuses a dead account cleanly.** There is exactly one way to get from an
     id or an address to a person here (`subjects.load_subject` / `resolve_by_email`), it
     returns `None` for deleted, deactivated and never-existed alike, and no caller can
     tell the difference. That is reference defect `auth.service.ts:996` — a reset token
     whose user had been deleted producing a raw driver error — designed out of the type
     rather than patched at the one site where it was noticed.

═══ WHAT "MFA" MEANS HERE, WHICH IS LESS THAN A READER WILL ASSUME ═══

**The second factor is an emailed six-digit code, and nothing else** (D-170). There is no
TOTP, no authenticator app, no shared secret, no QR code and no recovery-code sheet — those
were designed and then deliberately removed, so a reader who goes looking for them is
looking for something this system does not have. "The admin realm requires MFA" means
exactly: a correct password on the admin realm issues a session that can do ONE thing, which
is answer `POST /v1/auth/admin/login/otp`. Everything else refuses it.

The honest cost: the strength of that factor is the strength of the operator's mailbox. It
defends against a stolen password and not against a compromised email account, which a TOTP
secret would. ROADMAP §6 D-170 records that trade rather than leaving it to be discovered.

═══ WHY A PASSWORD PRODUCES A SESSION EVEN WHEN A SECOND FACTOR IS REQUIRED ═══

`sign_in` issues a real session row with `mfa_verified_at = NULL`, and answering the
challenge then ROTATES it (`sessions.rotate_session(..., mfa_verified_at=now)`). The
alternative — a separate short-lived "pre-auth token" carrying "this person proved a
password" — is what most implementations build, and it is a second credential type with its
own storage, expiry, revocation and confusion risk.

We do not need one, because `auth_sessions` already has the column and `rotate_session`
already exists to change a session's privilege level. A NULL `mfa_verified_at` on the admin
realm is not a usable credential: `core/auth.py::_require_second_factor` refuses any admin
principal without a second factor, and `MFA_REQUIRED_REALMS` is where that lives. So the
partial session opens exactly one door — the MFA step — and rotating it on completion is
the session-fixation defence OWASP asks for, applied at the moment of privilege change it
was designed for. One credential type, one revocation path, one thing to reason about.

═══ WHAT IS AUDITED, AND WHY NOT `consent_ledger` ═══

Every authentication event lands in `audit_log`: `auth.login_succeeded`,
`auth.login_failed`, `auth.logout`, `auth.password_reset_requested`,
`auth.password_changed`, `auth.login_password_accepted`, `auth.mfa_failed`,
`auth.email_verified`, `auth.sessions_revoked`, `auth.invitation_accepted`,
`auth.admin_bootstrapped` and `auth.admin_bootstrap_completed`.

**Not `consent_ledger`, and D-165's own reasoning is the precedent.** That ledger records a
DATA PRINCIPAL'S consent under DPDP — a person agreeing to be called, to be messaged, to
have their data used a particular way. Signing in is not consent to anything; it is the
Data Fiduciary authenticating access to its own systems, which is a security control and is
evidenced by the security log. Writing sign-ins into `consent_ledger` would dilute the one
record a DPDP audit actually reads, and `audit_log` is already hash-chained, append-only
and cross-tenant, which is exactly what an authentication trail needs.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from typing import Final, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.authn import otp, tokens
from apps.api.authn.credentials import (
    authenticate_subject,
    credential_still_holds,
    proved_password_hash,
    set_password,
)
from apps.api.authn.hashing import verify_password
from apps.api.authn.locks import lock_subject_credentials
from apps.api.authn.models import refuse_unknown_realm
from apps.api.authn.policy import normalize
from apps.api.authn.sessions import (
    IssuedSession,
    VerifiedSession,
    issue_session,
    revoke_session,
    revoke_subject_sessions,
    rotate_session,
)
from apps.api.authn.subjects import Subject, load_subject, mark_email_verified, resolve_by_email
from apps.api.authn.throttle import (
    OTP_BUDGET,
    RESET_BUDGET,
    clear,
    clear_password,
    penalty_delay_s,
    pseudo_subject,
    reserve,
    reserve_password,
)
from apps.api.compliance.audit import write_audit
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.db.session import credential_session, untenanted_session
from apps.api.reliability.service import enqueue_outbox

log = get_logger(__name__)

#: Which realms cannot be entered without a second factor. Mirrors — and is asserted equal
#: to — `core/auth.MFA_REQUIRED_REALMS`, which is the gate the token verifier applies. Two
#: copies of one fact would be a way for the sign-in path and the verification path to
#: disagree about whether an operator needs MFA, so `tests/authn_mfa_test.py` pins that
#: they are the same set rather than trusting this comment.
MFA_REQUIRED_REALMS: Final[frozenset[str]] = frozenset({"admin"})

#: The outbox job that delivers an auth email. Registered in `apps/workers/settings.FUNCTIONS`
#: — an unregistered job is not a dormant feature, it is a row walking its retry ladder into
#: the DLQ while the screen says the email was sent (`tests/job_registration_test.py`).
AUTH_EMAIL_JOB: Final = "deliver_auth_email"

#: The realm an invitation email's link belongs to. A constant rather than a literal at the
#: call site, because `email_render.render` picks the console host off it — an admin-realm
#: invitation would mail a link to `admin.whybvoice.com`, where the page does not exist.
#: Invitations are always CLIENT-realm (`authn/invitations.INVITE_REALM` says why).
INVITE_EMAIL_REALM: Final = "client"

#: The same fact for the operator setup link, in the other direction: the console host
#: `email_render.render` renders is `admin.whybvoice.com` and the page there is `/bootstrap`.
#: An operator setup link mailed with `realm="client"` would point at the client app, which
#: does not serve it — the failure would be a 404 in somebody's browser, an hour after the
#: only copy of a single-use token was sent.
ADMIN_EMAIL_REALM: Final = "admin"

#: The OTP purpose that IS the second factor. Named once so `sign_in`, the resend and the
#: verify step cannot drift onto different purposes — which would be a challenge nobody can
#: answer, since the purpose is inside the code's hash domain.
LOGIN_CHALLENGE: Final = "login_challenge"

#: The OTP purpose that re-proves a second factor for a session that already has one
#: (C-09, D-178). Distinct from `LOGIN_CHALLENGE` for the reason `authn/models.OTP_PURPOSES`
#: gives: the purpose is inside the code's HMAC domain and `issue_challenge` retires only
#: its own purpose's live challenge, so a step-up request cannot silently retire the code an
#: operator is mid-way through typing to finish signing in — and a login code cannot answer
#: a step-up prompt.
STEP_UP: Final = "step_up"

#: What `sign_in` concluded. A closed vocabulary because the frontend switches on it.
#: `otp_required` rather than `mfa_required`, because naming it after the MECHANISM is what
#: stops the next reader looking for an authenticator app that does not exist.
LoginStatus = Literal["authenticated", "otp_required"]

#: The least time a password-reset request takes to answer, whether or not the address has
#: an account (`request_password_reset` argues the number's job). Roughly forty times the
#: known path's measured cost, and short enough that nobody waiting on the form notices.
RESET_RESPONSE_FLOOR_S: Final = 0.25
#: The same floor on a refused sign-in (`_failure_floor`).
SIGN_IN_FAILURE_FLOOR_S: Final = 0.25


@dataclass(frozen=True, slots=True)
class LoginOutcome:
    """A successful password check, and what still stands between it and a usable session.

    `session` is always present — see the module docstring on why a partial session is a
    real session with `mfa_verified_at = NULL` rather than a second credential type.
    """

    status: LoginStatus
    session: IssuedSession
    subject_id: UUID


def _invalid_credentials() -> ProblemError:
    """THE refusal. One sentence for every way signing in can fail.

    Unknown address, wrong password, deactivated account, deleted account, an address that
    is ambiguous in our own data — all of it produces this, with this status and this body.
    OWASP's Authentication Cheat Sheet asks for exactly this ("Login failed; Invalid user ID
    or password") and the reference implementation's `check-identifier` endpoint is what
    happens when the rule is applied per-endpoint instead of per-answer.
    """
    return ProblemError(
        kind="auth",
        code="invalid_credentials",
        title="Sign-in failed",
        detail="That email address and password do not match an account.",
        remediation="Check the address and password, or reset your password.",
    )


def _code_refused(outcome: otp.CodeOutcome, *, code: str) -> ProblemError:
    """The refusal for a code that did not verify: expired, or simply not the code.

    `code` keeps each route's established name (`invalid_second_factor` for sign-in
    and step-up, `invalid_code` for the account's own OTP); expiry is one name everywhere
    because the remedy is the same everywhere — ask for a new code.
    """
    if outcome == "expired":
        return ProblemError(
            kind="auth",
            code="code_expired",
            title="That code has expired",
            detail="Codes work for ten minutes after they are sent.",
            remediation="Ask for a new code and enter the one in the latest email.",
        )
    return ProblemError(
        kind="auth",
        code=code,
        title="That code did not work",
        detail="The code was not accepted.",
        remediation="Check the most recent email, or ask for a new code.",
    )


def _resend_too_soon(wait_s: int) -> ProblemError:
    return ProblemError(
        kind="transient",
        code="resend_too_soon",
        title="A code was sent moments ago",
        detail="A new code can be sent once a minute.",
        status=429,
        remediation=f"Use the code in the latest email, or ask again in {wait_s} seconds.",
        headers={"Retry-After": str(wait_s)},
    )


async def _equalise(count: int) -> None:
    """Serve the backoff delay a failure earned.

    Separated so the delay is one line at each call site and so the curve lives in
    `throttle.penalty_delay_s` where it is tested without waiting. `asyncio.sleep` yields
    the event loop, so this costs a coroutine and no thread — and the curve is capped for
    exactly that reason (see `penalty_delay_s`).
    """
    delay = penalty_delay_s(count)
    if delay:
        await asyncio.sleep(delay)


async def _failure_floor(started: float) -> None:
    """A refused sign-in answers no sooner than `SIGN_IN_FAILURE_FLOOR_S` after it began.

    The dummy Argon2 check equalises the WORK; it cannot equalise the `auth.login_failed`
    audit append, which only a real account's wrong password pays and which takes the
    chain's advisory lock — the 5x gap `request_password_reset` measured. A parked
    coroutine closes it without handing an unauthenticated caller any CPU, the argument
    `RESET_RESPONSE_FLOOR_S` makes. Only failures wait: a success has already told the
    caller the account exists.
    """
    remaining = SIGN_IN_FAILURE_FLOOR_S - (time.monotonic() - started)
    if remaining > 0:
        await asyncio.sleep(remaining)


# ─────────────────────────────── sign in ────────────────────────────────────


async def sign_in(
    *, realm: str, email: str, password: str, ip: str | None, now: datetime | None = None
) -> LoginOutcome:
    """Prove a password and start a session. Raises `_invalid_credentials` for every failure.

    THE UNKNOWN-SUBJECT PATH IS THE INTERESTING ONE and it is written to cost the same as
    the known one, in every observable dimension:

      * it consumes a throttle budget, against `throttle.pseudo_subject(realm, email)` — a
        stable id derived from the address through the code key. Without this, an attacker
        could tell real addresses from fake ones by which ones eventually produce a 429;
      * it runs a REAL Argon2 verification against a dummy hash
        (`hashing.verify_password_blocking` with `stored_hash=None`), which is 20-30ms of
        the same work the real path does. Returning early here is the four-orders-of-
        magnitude timing oracle that OWASP's cheat sheet describes;
      * it pays the same backoff delay;
      * and it raises the same error with the same status and body.

    `tests/authn_enumeration_test.py` measures the timing property rather than asserting
    that the code looks right.
    """
    refuse_unknown_realm(realm)
    started = time.monotonic()
    at = now or datetime.now(UTC)
    subject = await resolve_by_email(realm, email)

    if subject is None:
        # Everything the real path does, against a subject that does not exist.
        ghost = pseudo_subject(realm, email)
        attempt = await reserve_password(realm=realm, subject_id=ghost, source=ip)
        await verify_password(password, None)
        await _equalise(attempt)
        await _failure_floor(started)
        log.info("auth_login_unknown_subject", extra={"realm": realm})
        raise _invalid_credentials()

    attempt = await reserve_password(realm=realm, subject_id=subject.subject_id, source=ip)
    async with credential_session() as session:
        proved = await proved_password_hash(
            session, realm=realm, subject_id=subject.subject_id, password=password, now=at
        )
    if proved is None:
        await _audit(
            action="auth.login_failed",
            realm=realm,
            subject_id=subject.subject_id,
            ip=ip,
        )
        await _equalise(attempt)
        await _failure_floor(started)
        raise _invalid_credentials()

    await clear_password(realm=realm, subject_id=subject.subject_id, source=ip)

    needs_second_factor = realm in MFA_REQUIRED_REALMS
    async with credential_session() as session:
        # A reset or change that committed since the check above revoked every session
        # that existed then, and this one did not exist yet.
        if not await credential_still_holds(
            session, realm=realm, subject_id=subject.subject_id, password_hash=proved
        ):
            log.info(
                "auth_login_password_changed_meanwhile",
                extra={"realm": realm, "subject_id": str(subject.subject_id)},
            )
            raise _invalid_credentials()
        issued = await issue_session(session, realm=realm, subject_id=subject.subject_id, now=at)
        mail_code = needs_second_factor
        if needs_second_factor:
            # Inside `OTP_RESEND_COOLDOWN` of the last code, the one already mailed stands:
            # the code belongs to the subject, not the session, so it answers this session
            # too. Re-issuing here was a resend with no cooldown — repeated sign-ins mailed
            # a code each and retired the one the person was typing.
            await lock_subject_credentials(session, realm=realm, subject_id=subject.subject_id)
            mail_code = not await otp.has_fresh_live_challenge(
                session,
                purpose=LOGIN_CHALLENGE,
                realm=realm,
                subject_id=subject.subject_id,
                now=at,
            )
        if mail_code:
            # Minted and queued in the SAME transaction as the session, so there is no
            # state in which a half-authenticated session exists with no challenge to
            # answer — and none in which a code was mailed for a session that rolled back.
            challenge = await otp.issue_challenge(
                session,
                purpose=LOGIN_CHALLENGE,
                realm=realm,
                subject_id=subject.subject_id,
                now=at,
            )
            await _enqueue_auth_email(
                session,
                kind=f"otp_{LOGIN_CHALLENGE}",
                realm=realm,
                to=subject.email,
                secret=challenge.code,
            )
    await _audit(
        action="auth.login_password_accepted" if needs_second_factor else "auth.login_succeeded",
        realm=realm,
        subject_id=subject.subject_id,
        ip=ip,
        object_id=str(issued.session_id),
    )
    return LoginOutcome(
        status="otp_required" if needs_second_factor else "authenticated",
        session=issued,
        subject_id=subject.subject_id,
    )


async def complete_second_factor(
    *, verified: VerifiedSession, code: str, ip: str | None, now: datetime | None = None
) -> IssuedSession:
    """Finish a sign-in by answering the emailed challenge. Rotates the session on success.

    ═══ THIS IS THE WHOLE OF "MFA" IN THIS PRODUCT (D-170) ═══

    There is no authenticator app, no shared secret, no QR code and no recovery-code sheet.
    The second factor is POSSESSION OF THE MAILBOX ON FILE, demonstrated by a six-digit code
    with a ten-minute life, a five-guess budget on the row and a five-failure budget in
    Redis. A reader looking for TOTP will not find it, and that is the design rather than a
    gap — the founder's decision, recorded in ROADMAP §6 D-170.

    What that buys and what it costs, said plainly: it is one mechanism instead of three
    (secret storage, enrolment, recovery), it needs no device and no enrolment step, and an
    operator who loses their phone is not locked out. What it does NOT do is defend against
    an attacker who already controls the mailbox — which a TOTP secret would — so the
    strength of the admin realm's second factor is the strength of the operator's email
    account. That is the honest framing and it is why this is a decision-log entry rather
    than an implementation detail.

    Rotation rather than an UPDATE of `mfa_verified_at`, because completing a second factor
    IS a privilege-level change and OWASP's session-fixation defence asks for a new
    identifier at exactly that moment. `rotate_session` carries `absolute_expires_at`
    forward, so a session cannot extend its life by passing the challenge.
    """
    realm, subject_id = verified.realm, verified.subject_id
    attempt = await reserve(OTP_BUDGET, realm=realm, subject_id=subject_id)

    at = now or datetime.now(UTC)
    async with credential_session() as session:
        outcome = await otp.check_challenge(
            session,
            purpose=LOGIN_CHALLENGE,
            realm=realm,
            subject_id=subject_id,
            code=code,
            now=at,
        )
    if outcome != "accepted":
        await _audit(action="auth.mfa_failed", realm=realm, subject_id=subject_id, ip=ip)
        await _equalise(attempt)
        raise _code_refused(outcome, code="invalid_second_factor")
    await clear(OTP_BUDGET, realm=realm, subject_id=subject_id)

    # The subject is re-checked HERE and not only at password time: a person deactivated
    # between typing their password and typing their code must not complete the sign-in.
    if await load_subject(realm, subject_id) is None:
        raise _invalid_credentials()

    async with credential_session() as session:
        rotated = await rotate_session(session, verified=verified, mfa_verified_at=at, now=at)
    await _audit(
        action="auth.login_succeeded",
        realm=realm,
        subject_id=subject_id,
        ip=ip,
        object_id=str(rotated.session_id),
    )
    return rotated


async def _hold_resend_cooldown(
    session: AsyncSession, *, purpose: str, realm: str, subject_id: UUID, at: datetime
) -> None:
    """One mailed code per `otp.OTP_RESEND_COOLDOWN` per subject and purpose, or 429.

    Under the subject's credential lock so two racing requests cannot both read "no recent
    code" (`resend_second_factor` argues it). Shared by every path that mails a code.
    """
    await lock_subject_credentials(session, realm=realm, subject_id=subject_id)
    wait_s = await otp.resend_wait_s(
        session, purpose=purpose, realm=realm, subject_id=subject_id, now=at
    )
    if wait_s > 0:
        raise _resend_too_soon(wait_s)


async def resend_second_factor(*, verified: VerifiedSession, now: datetime | None = None) -> None:
    """Mail a fresh challenge for a session that is waiting on one.

    Issuing a new code RETIRES the previous one (`otp.issue_challenge`), so "resend" cannot
    be used to accumulate parallel codes and multiply the guess budget. The caller is a
    half-authenticated session, so there is no identifier to probe and no address to choose
    — the code goes to the mailbox on file for the subject the session already names.

    WHAT BOUNDS MAIL-BOMBING, said out loud because this is the one endpoint that sends an
    email on demand: reaching it at all requires a session, which requires the correct
    password, so an abuser who can call it can simply sign in — there is no capability here
    they do not already have. Above that, one code per `otp.OTP_RESEND_COOLDOWN` per
    subject (429 `resend_too_soon` with `Retry-After`, which the sign-in screen's countdown
    mirrors), and `core/ratelimit`'s `auth` profile caps the CALLER at 20 requests/minute
    across all of `/v1/auth/**`. It is deliberately NOT charged to
    `OTP_BUDGET`: that budget is the victim's five guesses, and letting resends consume it
    would let a resend loop lock the legitimate user out of answering their own challenge.
    """
    realm, subject_id = verified.realm, verified.subject_id
    subject = await load_subject(realm, subject_id)
    if subject is None:
        raise _invalid_credentials()
    at = now or datetime.now(UTC)
    async with credential_session() as session:
        # Under the subject's credential lock, so two resends racing inside the cooldown
        # cannot both read "no recent code" and both mail one. `issue_challenge` takes the
        # same transaction-scoped lock again, which Postgres grants re-entrantly.
        await _hold_resend_cooldown(
            session, purpose=LOGIN_CHALLENGE, realm=realm, subject_id=subject_id, at=at
        )
        challenge = await otp.issue_challenge(
            session, purpose=LOGIN_CHALLENGE, realm=realm, subject_id=subject_id, now=at
        )
        await _enqueue_auth_email(
            session,
            kind=f"otp_{LOGIN_CHALLENGE}",
            realm=realm,
            to=subject.email,
            secret=challenge.code,
        )


async def sign_out(
    *, verified: VerifiedSession, ip: str | None, now: datetime | None = None
) -> None:
    """End this one session. Idempotent — a second call is a no-op, not an error."""
    async with credential_session() as session:
        await revoke_session(session, session_id=verified.session_id, reason="signed_out", now=now)
    await _audit(
        action="auth.logout",
        realm=verified.realm,
        subject_id=verified.subject_id,
        ip=ip,
        object_id=str(verified.session_id),
    )


async def sign_out_everywhere(
    *, verified: VerifiedSession, ip: str | None, now: datetime | None = None
) -> int:
    """End every session this person holds in this realm. Returns how many."""
    async with credential_session() as session:
        count = await revoke_subject_sessions(
            session, realm=verified.realm, subject_id=verified.subject_id, now=now
        )
    await _audit(
        action="auth.sessions_revoked",
        realm=verified.realm,
        subject_id=verified.subject_id,
        ip=ip,
        summary={"revoked": count},
    )
    return count


async def refresh(*, verified: VerifiedSession, now: datetime | None = None) -> IssuedSession:
    """Mint a new token for a live session, keeping its lifetime and its MFA state.

    The session is already valid — `verify_session` said so — so this is not an
    authentication step; it is the client asking for a fresh identifier, which is free to
    grant and useful because it shortens how long any one token has been in circulation.
    `rotate_session` defaults `mfa_verified_at` to the value the old session carried, so a
    refresh can never silently downgrade a session that had completed a second factor.
    """
    async with credential_session() as session:
        return await rotate_session(session, verified=verified, now=now)


# ──────────────────────── step-up re-authentication ──────────────────────────


async def request_step_up(
    *, verified: VerifiedSession, ip: str | None, now: datetime | None = None
) -> None:
    """Mail a fresh step-up code to the mailbox on file for this session's own subject.

    Same shape as `resend_second_factor` and for the same reasons: no email parameter, so
    there is nothing to probe and no way to make us mail a stranger; the caller already
    holds a session, so this endpoint grants no capability they lack. What differs is the
    PURPOSE, which keeps this challenge and a pending sign-in challenge from being each
    other (`STEP_UP`).
    """
    realm, subject_id = verified.realm, verified.subject_id
    subject = await load_subject(realm, subject_id)
    if subject is None:
        raise _invalid_credentials()
    at = now or datetime.now(UTC)
    async with credential_session() as session:
        # The sign-in resend's cooldown, under the same lock: without it every request here
        # mailed a code, bounded only by the 20/min `auth` profile.
        await _hold_resend_cooldown(
            session, purpose=STEP_UP, realm=realm, subject_id=subject_id, at=at
        )
        challenge = await otp.issue_challenge(
            session, purpose=STEP_UP, realm=realm, subject_id=subject_id, now=at
        )
        await _enqueue_auth_email(
            session,
            kind=f"otp_{STEP_UP}",
            realm=realm,
            to=subject.email,
            secret=challenge.code,
        )
    await _audit(action="auth.step_up_requested", realm=realm, subject_id=subject_id, ip=ip)


async def complete_step_up(
    *, verified: VerifiedSession, code: str, ip: str | None, now: datetime | None = None
) -> IssuedSession:
    """Answer a step-up challenge, restamping `mfa_verified_at` to now. Rotates the session.

    ROTATION, NOT AN `UPDATE`, for the reason `complete_second_factor` rotates: this IS a
    privilege change — the session goes from "cannot lift the halt" to "can" — and OWASP's
    session-fixation defence asks for a new identifier at exactly that moment.
    `rotate_session` carries `absolute_expires_at` forward, so re-proving a factor cannot be
    used to extend a session past the bound it was born with. That is the property that
    stops step-up from being a session-renewal loop.
    """
    realm, subject_id = verified.realm, verified.subject_id
    attempt = await reserve(OTP_BUDGET, realm=realm, subject_id=subject_id)
    at = now or datetime.now(UTC)
    async with credential_session() as session:
        outcome = await otp.check_challenge(
            session, purpose=STEP_UP, realm=realm, subject_id=subject_id, code=code, now=at
        )
    if outcome != "accepted":
        await _audit(action="auth.step_up_failed", realm=realm, subject_id=subject_id, ip=ip)
        await _equalise(attempt)
        raise _code_refused(outcome, code="invalid_second_factor")
    await clear(OTP_BUDGET, realm=realm, subject_id=subject_id)

    # Re-read the operator, exactly as `complete_second_factor` does: somebody removed from
    # the allowlist between asking for the code and typing it must not walk out of this
    # holding a session whose second factor is one second old.
    if await load_subject(realm, subject_id) is None:
        raise _invalid_credentials()

    async with credential_session() as session:
        rotated = await rotate_session(session, verified=verified, mfa_verified_at=at, now=at)
    await _audit(
        action="auth.step_up_completed",
        realm=realm,
        subject_id=subject_id,
        ip=ip,
        object_id=str(rotated.session_id),
    )
    return rotated


async def answer_action_code(
    *, verified: VerifiedSession, code: str, ip: str | None, now: datetime | None = None
) -> None:
    """Answer a step-up code WITHOUT restamping the session (D-730, client realm).

    The client realm has no second factor to re-prove (`MFA_REQUIRED_REALMS`), so there is
    no `mfa_verified_at` to move and no privilege change to rotate for. What a client code
    buys is a single-use proof for one action, which the route records after this returns.
    The challenge, the purpose and the throttle are `complete_step_up`'s exactly.
    """
    realm, subject_id = verified.realm, verified.subject_id
    attempt = await reserve(OTP_BUDGET, realm=realm, subject_id=subject_id)
    at = now or datetime.now(UTC)
    async with credential_session() as session:
        outcome = await otp.check_challenge(
            session, purpose=STEP_UP, realm=realm, subject_id=subject_id, code=code, now=at
        )
    if outcome != "accepted":
        await _audit(action="auth.step_up_failed", realm=realm, subject_id=subject_id, ip=ip)
        await _equalise(attempt)
        raise _code_refused(outcome, code="invalid_second_factor")
    await clear(OTP_BUDGET, realm=realm, subject_id=subject_id)
    if await load_subject(realm, subject_id) is None:
        raise _invalid_credentials()
    await _audit(action="auth.step_up_completed", realm=realm, subject_id=subject_id, ip=ip)


# ───────────────────────────── password reset ────────────────────────────────


async def request_password_reset(
    *, realm: str, email: str, ip: str | None, now: datetime | None = None
) -> None:
    """Send a reset link if that address has an account. Tells the caller NOTHING either way.

    Returns `None` on every path — there is no branch a caller can observe. OWASP's Forgot
    Password Cheat Sheet asks for "a consistent message for both existent and non-existent
    accounts" AND that "responses return in a consistent amount of time".

    ═══ THE BUDGET IS SPENT BEFORE THE BRANCH, AND IT USED NOT TO BE (D-198) ═══

    The throttle call sat INSIDE the `subject is None` arm, so an address with no account
    was refused with 429 after five requests and a real one answered 202 indefinitely.
    Measured, not inferred: eight requests for a live address produced eight 202s and eight
    queued emails; six for an unknown one produced 429 `too_many_attempts`. That is the
    identical back door `pseudo_subject`'s docstring closes on the sign-in path — "an
    attacker could tell real addresses from fake ones by whether a burst of attempts
    eventually produced a 429" — reappearing on the one form in this product that takes an
    arbitrary stranger's address as its whole input. It also meant nothing at all bounded
    reset mail to a known address.

    So the key is chosen first (`subject.subject_id`, or the stable pseudo-subject derived
    from the address) and the SAME two calls run on both paths, in the same order, before
    anything else happens. `RESET_BUDGET` is its own budget and not `OTP_BUDGET`; that
    constant argues why, and the argument is a denial-of-service one rather than a tidiness
    one.

    ═══ THE WALL CLOCK IS A FLOOR, NOT EQUAL WORK ═══

    The known path performs a token invalidation, a token insert, an outbox insert and an
    audit append (which takes the chain's advisory lock, so it slows with platform-wide write
    load); the unknown path performs none of them. Measured: about 6ms against 1ms, a 5x
    ratio — an account-existence oracle that averaging a handful of samples reads through
    network jitter, on the one form that takes a stranger's address as its whole input.

    Both paths therefore answer no sooner than `RESET_RESPONSE_FLOOR_S` after they start.
    The rejected alternative is giving the unknown path an Argon2 verification to match the
    sign-in path: that is CPU handed to an unauthenticated caller. A floor is an
    `asyncio.sleep` — a parked coroutine, no thread and no CPU — so it closes the gap without
    becoming a denial-of-service lever. The floor sits far above the known path's cost, so
    only a database stall longer than the floor itself can show through it.
    """
    refuse_unknown_realm(realm)
    started = time.monotonic()
    try:
        await _request_password_reset(realm=realm, email=email, ip=ip, now=now)
    finally:
        remaining = RESET_RESPONSE_FLOOR_S - (time.monotonic() - started)
        if remaining > 0:
            await asyncio.sleep(remaining)


async def _request_password_reset(
    *, realm: str, email: str, ip: str | None, now: datetime | None
) -> None:
    at = now or datetime.now(UTC)
    subject = await resolve_by_email(realm, email)
    # Before the branch, so that nothing about which arm is taken can be read off the
    # limiter. The pseudo-subject is derived through the code key, so the Redis keyspace
    # does not become a plaintext list of addresses somebody tried (`pseudo_subject`).
    budget_subject = subject.subject_id if subject is not None else pseudo_subject(realm, email)
    await reserve(RESET_BUDGET, realm=realm, subject_id=budget_subject)
    if subject is None:
        log.info("auth_reset_unknown_subject", extra={"realm": realm})
        return

    async with credential_session() as session:
        # Only the newest link works. Without this, "click forgot password three times"
        # leaves three live keys in a mailbox for an hour.
        await tokens.invalidate_outstanding(
            session,
            purpose="password_reset",
            realm=realm,
            subject_id=subject.subject_id,
            now=at,
        )
        issued = await tokens.issue_token(
            session,
            purpose="password_reset",
            realm=realm,
            subject_id=subject.subject_id,
            now=at,
        )
        await _enqueue_auth_email(
            session,
            kind="password_reset",
            realm=realm,
            to=subject.email,
            secret=issued.token,
        )
    await _audit(
        action="auth.password_reset_requested", realm=realm, subject_id=subject.subject_id, ip=ip
    )


async def confirm_password_reset(
    *, realm: str, token: str, password: str, ip: str | None, now: datetime | None = None
) -> None:
    """Burn a reset token and install a new password, ending every session.

    THREE THINGS HAPPEN AND ALL THREE ARE REQUIRED:

      1. the token is burned by CAS, so a link works once;
      2. the password is replaced;
      3. **every session for that subject is revoked** — ASVS V7 and the Forgot Password
         Cheat Sheet both require it, and the reason is the one case that matters: a person
         resetting their password because they think somebody else has it must not leave
         that somebody else signed in. Also every OTHER outstanding reset token, for the
         same reason.

    **WHAT IS DELIBERATELY *NOT* BURNED: OUTSTANDING OTP CHALLENGES**, and the argument is
    reachability rather than tidiness, because "only the newest secret survives" is a
    narrower promise than it sounds and the difference is worth writing down once.

    `invalidate_outstanding` below is scoped to `password_reset`, so a live
    `email_verify`, `login_challenge` or `step_up` code in `auth_otp_challenges` outlives
    this call. It cannot be spent. Every route that redeems one — `POST /otp/verify`,
    `POST /login/otp`, `POST /step-up/verify` — takes a session (`Depends(authed)` /
    `Depends(live)` in `authn/routes.py`), and step 3 above revokes EVERY session row for
    this subject in this realm unconditionally, the half-authenticated
    `mfa_verified_at IS NULL` ones included (`sessions.revoke_subject_sessions`). So the
    surviving code is a secret with no door: the only way back to one of those endpoints
    is to sign in with the password that was just replaced, and whoever can do that is the
    person this function just served.

    Burning them anyway would therefore buy no security and would cost the legitimate
    case — someone mid-verification in another tab, sent back to request another code for
    no reason. If an OTP purpose is ever added that is redeemable WITHOUT a session, this
    paragraph stops being true and the retirement has to be added here.

    THE SUBJECT IS RE-RESOLVED AFTER THE TOKEN IS BURNED, and that is reference defect
    `auth.service.ts:996`. Theirs updated `user` by the id on the token without checking the
    row was still there, so a token outliving a deleted account raised a driver error and
    became a 500. Here a `None` subject is a clean, actionable refusal — and the token is
    already spent, which is correct: a token naming a dead account should not stay live.

    THE BURN AND THE NEW PASSWORD SHARE ONE TRANSACTION, so a password the policy refuses
    rolls the burn back. `ResetConfirmIn` bounds only the shape while the blocklist applies
    at any length, so a request can pass the schema and fail `set_password`; the refusal
    tells the person to choose another password, and the link they hold has to still work
    when they do. The refusals that are
    about the TOKEN (wrong realm, dead subject) are raised after the transaction commits,
    so those burns stand.
    """
    refuse_unknown_realm(realm)
    at = now or datetime.now(UTC)
    subject: Subject | None = None
    async with credential_session() as session:
        redeemed = await tokens.redeem_token(session, purpose="password_reset", token=token, now=at)
        if redeemed is not None and redeemed.subject_id is not None and redeemed.realm == realm:
            subject = await load_subject(realm, redeemed.subject_id)
        if subject is not None:
            await set_password(
                session,
                realm=realm,
                subject_id=subject.subject_id,
                password=password,
                # The blocklist's context half: NIST names "the username, and derivatives
                # thereof". The address is already in hand from `load_subject`.
                email=subject.email,
                now=at,
            )
            await tokens.invalidate_outstanding(
                session,
                purpose="password_reset",
                realm=realm,
                subject_id=subject.subject_id,
                now=at,
            )
            await revoke_subject_sessions(
                session, realm=realm, subject_id=subject.subject_id, now=at
            )
    if redeemed is None or redeemed.subject_id is None or redeemed.realm != realm:
        raise _bad_token()
    if subject is None:
        # Deleted, deactivated, or removed from the operator allowlist since the link was
        # sent. A refusal a person can act on, NOT a 500 — see the docstring.
        log.warning(
            "auth_reset_subject_not_live",
            extra={"realm": realm, "subject_id": str(redeemed.subject_id)},
        )
        raise _bad_token()
    # The link reached this mailbox, so the address is proved (D-955): an account a reset
    # recovered needs no second round trip before it can be invited elsewhere.
    if subject.email_verified_at is None:
        await mark_email_verified(realm, subject.subject_id, at=at)
    await clear_password(realm=realm, subject_id=subject.subject_id, source=ip)
    # And the REQUEST budget, because this link being redeemed is proof the person asking
    # for the links is the person who owns the mailbox. Leaving it spent would mean somebody
    # who needed two attempts to find the right email is refused their next legitimate reset
    # for the rest of the window, which is the shape of penalty `throttle.clear` exists to
    # prevent (D-198).
    await clear(RESET_BUDGET, realm=realm, subject_id=subject.subject_id)
    await _audit(action="auth.password_changed", realm=realm, subject_id=subject.subject_id, ip=ip)


def _bad_token() -> ProblemError:
    """One refusal for unknown, expired, spent, wrong-realm and orphaned tokens.

    Distinguishing them would tell somebody holding a link they should not have whether it
    was ever real. The person who legitimately clicked an old link gets the same next step
    either way: ask for a new one.
    """
    return ProblemError(
        kind="business_rule",
        code="invalid_reset_token",
        title="That link is no longer usable",
        detail="This link has already been used or has expired.",
        remediation="Request a new password reset link and use the newest email.",
    )


# ──────────────────────── password change (signed in) ────────────────────────


def _wrong_current_password() -> ProblemError:
    """The refusal for a change whose CURRENT password did not verify.

    NAMED, unlike `_invalid_credentials`, and the difference is deliberate: the anonymous
    sign-in path must not tell a stranger which half was wrong, but this caller already
    holds a live session for the account they are changing, so there is no existence fact
    left to leak — only a person who mistyped, who needs to be told which field to fix.
    Answering "Sign-in failed" here would send them to the sign-in page they are already
    past.
    """
    return ProblemError(
        kind="auth",
        code="invalid_current_password",
        title="That is not your current password",
        detail="The current password you entered does not match the one on your account.",
        remediation=(
            "Check the current password and try again. If you cannot remember it, sign "
            "out and use the password-reset link on the sign-in page."
        ),
    )


def _password_unchanged() -> ProblemError:
    """Refuse a change that changes nothing.

    Not a strength rule — `authn/policy.py` owns those. This is about the ACT: somebody
    replacing a password they believe is compromised, who submits the same value twice by
    accident, would be told "done", have every other session revoked, and walk away
    believing the credential the attacker holds is dead. The revocation is real and the
    reassurance is false, which is the worst combination available.
    """
    return ProblemError(
        kind="validation",
        code="password_unchanged",
        title="That is the password you already have",
        detail="The new password is the same as your current one, so nothing would change.",
        remediation="Choose a different password — a passphrase of unrelated words.",
        fields=[{"field": "new_password", "rule": "changed", "message": "must differ"}],
    )


@dataclass(frozen=True, slots=True)
class PasswordChange:
    """What a self-service change produced: a fresh credential, and a body count.

    Two values rather than one because the route needs both and they go to different
    places — `session` into a `Set-Cookie`, `revoked_others` into the response body — and a
    caller that had to count the revocations itself would be a second implementation of the
    thing `change_password` just did.
    """

    session: IssuedSession
    revoked_others: int


async def change_password(
    *,
    verified: VerifiedSession,
    current_password: str,
    new_password: str,
    ip: str | None,
    now: datetime | None = None,
) -> PasswordChange:
    """Replace a signed-in person's own password. Returns the new session and what died.

    THE SELF-SERVICE HALF OF `confirm_password_reset`, and it exists because the reset
    flow's only proof is a mailbox: somebody who believes their account is compromised had
    to sign OUT and depend on the very mailbox in doubt. `POST /logout/all` covered half of
    that — it ends the sessions and leaves the attacker holding a credential that still
    signs in.

    WHAT PROVES IT IS THEM. The CURRENT PASSWORD, always, on both realms. ASVS 5.0 §6.2.3
    is unambiguous — "Verify that password change functionality requires the user's current
    and new password" (`0x15-V6-Authentication.md`, read 2026-09-07) — and in this system
    it is the only evidence available on the client realm at all: step-up reads
    `auth_sessions.mfa_verified_at`, which `service.MFA_REQUIRED_REALMS` never stamps
    outside `admin`. The admin realm is held to BOTH (the freshness gate is applied at the
    route, where `authn/stepup.py` lives), and neither substitutes for the other: an
    emailed step-up code proves possession of the mailbox, which is exactly what an
    attacker who has taken over the mailbox also has, and the password proves knowledge of
    the credential being replaced.

    WHAT SURVIVES AND WHAT DIES, which is the whole point of the endpoint:

      * the caller's own session survives — ROTATED, not merely spared. A stolen cookie is
        a copy of the victim's OWN token, so "revoke everything except the caller's row"
        would spare precisely the session the attacker is holding. Rotation mints a new
        token that only the person who answered this request receives, supersedes the row
        both parties were sharing, and the revocation below then kills that superseded row
        too. This is also ASVS 5.0 §7.2.4 ("a new session token on user authentication,
        including re-authentication") applied at the moment a password was re-proved.
      * every OTHER session in this realm dies (ASVS 5.0 §7.4.3). The standard asks for the
        OPTION to end them; this ends them unconditionally, because the audience for a
        self-service change is somebody who thinks they are compromised, and an unticked
        box would be the default that fails them.

    IF THE THIEF REPLAYS THE SUPERSEDED TOKEN, `verify_session` reads it as reuse and
    revokes the whole family — including the fresh session this call just issued. That
    signs the legitimate person out and it is the correct outcome, not a wart: the replay
    IS evidence the token leaked, they know their new password, and nobody who does not is
    getting in.

    THE STORE, THE ROTATION AND THE REVOCATION SHARE ONE TRANSACTION, which is the contract
    `credentials.set_password` states in its docstring and the census in
    `tests/authn_credential_revocation_test.py` enforces on every caller.
    """
    realm, subject_id = verified.realm, verified.subject_id
    at = now or datetime.now(UTC)

    # The account is re-read rather than trusted from the session row (BACKEND-PATTERNS
    # §7), and the address it carries is what `policy.assert_password_allowed` compares the
    # new password against — the context half of the blocklist.
    subject = await load_subject(realm, subject_id)
    if subject is None:
        raise _invalid_credentials()

    attempt = await reserve_password(realm=realm, subject_id=subject_id, source=ip)
    async with credential_session() as session:
        ok = await authenticate_subject(
            session, realm=realm, subject_id=subject_id, password=current_password, now=at
        )
    if not ok:
        await _audit(
            action="auth.password_change_failed", realm=realm, subject_id=subject_id, ip=ip
        )
        # The same counter a sign-in spends, on purpose: an attacker holding a live cookie
        # but not the password must not get an unmetered oracle here that the sign-in form
        # denies them.
        await _equalise(attempt)
        raise _wrong_current_password()
    await clear_password(realm=realm, subject_id=subject_id, source=ip)

    # AFTER the current password is proved, so this cannot be used to test a guess against
    # the stored one without spending the budget above.
    if normalize(new_password) == normalize(current_password):
        raise _password_unchanged()

    async with credential_session() as session:
        await set_password(
            session,
            realm=realm,
            subject_id=subject_id,
            password=new_password,
            email=subject.email,
            now=at,
        )
        # A reset link mailed before the change would otherwise stay redeemable for the
        # rest of its hour, and whoever holds it could replace the password just chosen
        # (OWASP Forgot Password Cheat Sheet; `confirm_password_reset` burns them too).
        await tokens.invalidate_outstanding(
            session, purpose="password_reset", realm=realm, subject_id=subject_id, now=at
        )
        rotated = await rotate_session(session, verified=verified, now=at)
        revoked = await revoke_subject_sessions(
            session,
            realm=realm,
            subject_id=subject_id,
            # `subject_revoked` — the default — and NOT a new `password_changed` member.
            # `authn/models.REVOCATION_REASONS` is a closed vocabulary mirrored by a CHECK
            # constraint, and its own comment already names a password change as this
            # reason. Widening it for one caller would cost a migration and give an
            # operator reading the column a distinction they can already make from the
            # `auth.password_changed` row this function writes to `audit_log`.
            except_session_id=rotated.session_id,
            now=at,
        )
    await _audit(
        action="auth.password_changed",
        realm=realm,
        subject_id=subject_id,
        ip=ip,
        object_id=str(rotated.session_id),
        summary={"revoked": revoked, "self_service": True},
    )
    return PasswordChange(session=rotated, revoked_others=revoked)


# ──────────────────────────── OTP challenge ──────────────────────────────────


async def request_otp(
    *, realm: str, subject_id: UUID, purpose: str, now: datetime | None = None
) -> None:
    """Email a numeric challenge to a subject who is already partly identified.

    Takes a `subject_id` rather than an address on purpose: every caller reaches this with a
    subject it has already established (a live session, or a password that just verified),
    so there is no identifier to probe and no oracle to equalise. An OTP endpoint that
    accepted a bare email address would be a way to make us send mail to arbitrary
    addresses, which is a spam vector even when it leaks nothing.
    """
    refuse_unknown_realm(realm)
    subject = await load_subject(realm, subject_id)
    if subject is None:
        raise _invalid_credentials()
    at = now or datetime.now(UTC)
    async with credential_session() as session:
        await _hold_resend_cooldown(
            session, purpose=purpose, realm=realm, subject_id=subject_id, at=at
        )
        issued = await otp.issue_challenge(
            session, purpose=purpose, realm=realm, subject_id=subject_id, now=at
        )
        await _enqueue_auth_email(
            session, kind=f"otp_{purpose}", realm=realm, to=subject.email, secret=issued.code
        )


async def confirm_otp(
    *,
    realm: str,
    subject_id: UUID,
    purpose: str,
    code: str,
    ip: str | None,
    now: datetime | None = None,
) -> None:
    """Spend one guess against the live challenge. Raises on failure."""
    refuse_unknown_realm(realm)
    attempt = await reserve(OTP_BUDGET, realm=realm, subject_id=subject_id)
    at = now or datetime.now(UTC)
    async with credential_session() as session:
        outcome = await otp.check_challenge(
            session, purpose=purpose, realm=realm, subject_id=subject_id, code=code, now=at
        )
    if outcome != "accepted":
        await _equalise(attempt)
        raise _code_refused(outcome, code="invalid_code")
    await clear(OTP_BUDGET, realm=realm, subject_id=subject_id)
    if purpose == "email_verify":
        await mark_email_verified(realm, subject_id, at=at)
        await _audit(action="auth.email_verified", realm=realm, subject_id=subject_id, ip=ip)


# ──────────────────────────── shared helpers ─────────────────────────────────


async def enqueue_invitation_email(session: AsyncSession, *, to: str, token: str) -> None:
    """Mail a team invitation link, in the transaction that minted the token (D-190).

    PUBLIC where `_enqueue_auth_email` is private, because this one is called from OUTSIDE
    this package — `tenancy/routes.invite_member` owns the invitation, `authn` owns the
    mailer, and the alternative was a second enqueue site spelling the payload by hand.

    WHY THIS FUNCTION EXISTS AT ALL. `InvitationCreatedOut.token` used to hand the raw
    token back to the INVITER, and the field's own docstring said the owner would send the
    link on because the client realm had no mailer. It has had one since D-170. What the
    gap cost is D-185: an owner of any tenant could invite an address they do not control,
    read the token out of their own 201, and redeem it — taking the global `users` row for
    that address. D-185 stopped the escalation and could not stop the SQUAT, because the
    squat is possible for exactly as long as anyone but the invitee can see the token.

    So the token now goes only where it was always supposed to go: the invited mailbox.

    The email names the business and, when a teammate sent it, that person. Both are read
    from the invitation row here, so every sender gets them. An operator is not in `users`,
    so an invitation from our own console names the business alone.
    """
    names = (
        await session.execute(
            text(
                "SELECT o.name, u.name FROM invitations i "
                "JOIN organizations o ON o.id = i.tenant_id "
                "LEFT JOIN users u ON u.id = i.created_by WHERE i.token_hash = :hash"
            ),
            {"hash": sha256(token.encode()).hexdigest()},
        )
    ).first()
    await _enqueue_auth_email(
        session,
        kind="invite_password",
        realm=INVITE_EMAIL_REALM,
        to=to,
        secret=token,
        names={"business": names[0], "inviter": names[1]} if names is not None else None,
    )


async def enqueue_admin_setup_email(session: AsyncSession, *, to: str, token: str) -> None:
    """Mail an operator their single-use setup link, in the transaction that minted it.

    PUBLIC for the same reason `enqueue_invitation_email` is: the caller
    (`authn/operators.py`) owns the operator account and this package owns the mailer, and
    the alternative is a second site spelling the outbox payload by hand.

    THE ADMIN REALM IS PASSED EXPLICITLY and decides where the link points —
    `admin.whybvoice.com/bootstrap`, the page that POSTs the token to
    `/v1/auth/admin/bootstrap/confirm`. `invite_password` would render the CLIENT
    workspace's accept-invitation URL, which the operator console does not serve.

    ONE PURPOSE FOR ONE ACT. `admin_bootstrap` was minted for the first administrator and
    now covers every operator account's FIRST password, which is the same act performed by
    a different authority: the deploy script vouches for operator one, an existing
    superadmin vouches for the rest. Splitting it into a second purpose would mean two
    token lifetimes, two redemption routes and two ways to get a password onto an
    `admin_users` row — and `confirm_bootstrap` already refuses a row that has one, which
    is the property that keeps either flow from becoming an unaudited password reset.
    """
    await _enqueue_auth_email(
        session, kind="admin_bootstrap", realm=ADMIN_EMAIL_REALM, to=to, secret=token
    )


async def _enqueue_auth_email(
    session: AsyncSession,
    *,
    kind: str,
    realm: str,
    to: str,
    secret: str,
    names: Mapping[str, str | None] | None = None,
) -> None:
    """Queue delivery in the SAME transaction that created the secret.

    The outbox is the reliability triad's answer (BACKEND-PATTERNS §4) and it is the right
    one here for a specific reason: a reset token committed without its email is a person
    who never gets the link, and an email sent for a token that rolled back is a link that
    does not work. One transaction, one fate.

    THE SECRET IS IN THE PAYLOAD, and that is a considered trade rather than an oversight.
    `outbox_messages.payload` is a jsonb column in the same database — so for the ten
    seconds before the dispatcher picks it up, the plaintext token exists in a row. The
    alternative is storing a reversible copy somewhere else, which is the same exposure with
    more moving parts. What bounds it: the token is single-use and short-lived,
    `hide_parameters=True` on the engine keeps it out of any DBAPI error string, it is NOT
    logged, `redact_mapping` covers the audit path — and the payload is CLEARED by the
    statement that marks the row published (`reliability.service.mark_outbox_published`).

    **THAT LAST CLAUSE USED TO READ "the row is deleted on successful dispatch", AND IT WAS
    FALSE.** Publishing UPDATEs the row; nothing deleted it until
    `retention.prune_reliability_tables` reached it ninety days later. So the bound this
    paragraph rested on did not exist, and a live reset token sat in a jsonb column for a
    quarter of a year. The scrub is now part of the same statement as the status flip, which
    is what makes the sentence true rather than intended — `tests/outbox_payload_scrub_test.py`
    is the assertion, because a comment cannot fail a build.
    """
    await enqueue_outbox(
        session,
        job=AUTH_EMAIL_JOB,
        payload={"kind": kind, "realm": realm, "to": to, "secret": secret, **(names or {})},
    )


async def _audit(
    *,
    action: str,
    realm: str,
    subject_id: UUID,
    ip: str | None,
    object_id: str | None = None,
    summary: dict[str, object] | None = None,
) -> None:
    """One authentication event, in the hash-chained ledger.

    Its OWN transaction, because most callers here have already closed theirs — a sign-in
    commits the session row before the audit row exists. That is a deliberate ordering: the
    alternative is holding the credential transaction open across the audit chain's
    advisory lock (`compliance.audit.lock_chain`), which would serialise every concurrent
    sign-in behind one lock for the duration of a session INSERT.

    `actor_type` is spelled explicitly rather than derived from a `Principal`, because there
    is no principal yet on the paths that matter most — a failed login has no actor this
    system recognises, and passing `None` would record it as `system`, which is a lie about
    who tried.
    """
    async with untenanted_session() as session:
        await write_audit(
            session,
            action=action,
            actor_type="admin" if realm == "admin" else "user",
            object_type="auth_subject",
            object_id=object_id or str(subject_id),
            ip=ip,
            summary=summary,
        )


async def find_subject_for_session(realm: str, subject_id: UUID) -> Subject | None:
    """Re-read the person behind a live session. Exposed for the `GET /session` bootstrap.

    Deliberately NOT cached and deliberately not derived from the session row: BACKEND-
    PATTERNS §7 requires deactivation to bite on the next request, and a session that
    answered from its own copy of "who this is" would keep answering after the account was
    disabled.
    """
    return await load_subject(realm, subject_id)


async def has_password(realm: str, subject_id: UUID) -> bool:
    """Does this subject have a first-party password yet?

    Read by the invitation flow, which must not silently overwrite an existing password
    when somebody redeems a second invitation with a different one.
    """
    async with credential_session() as session:
        row = (
            await session.execute(
                text("SELECT 1 FROM auth_credentials WHERE realm = :realm AND subject_id = :sub"),
                {"realm": realm, "sub": subject_id},
            )
        ).first()
    return row is not None


__all__ = [
    "AUTH_EMAIL_JOB",
    "LOGIN_CHALLENGE",
    "MFA_REQUIRED_REALMS",
    "STEP_UP",
    "LoginOutcome",
    "LoginStatus",
    "PasswordChange",
    "change_password",
    "complete_second_factor",
    "complete_step_up",
    "confirm_otp",
    "confirm_password_reset",
    "enqueue_admin_setup_email",
    "find_subject_for_session",
    "has_password",
    "refresh",
    "request_otp",
    "request_password_reset",
    "request_step_up",
    "resend_second_factor",
    "sign_in",
    "sign_out",
    "sign_out_everywhere",
]
