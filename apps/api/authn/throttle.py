"""Failed-attempt budgets: what stops online guessing without becoming a DoS lever.

`core/ratelimit.py` already bounds how many REQUESTS a caller may make — the `auth`
profile is 20/minute per caller and every `/v1/auth/**` path is under it. That is a
volume control and it is not enough on its own: it counts requests regardless of outcome,
so it treats a person who typed their password wrong twice exactly like an attacker
grinding a dictionary from a botnet, and it is keyed on the CALLER, which an attacker with
a thousand addresses simply spreads across.

This module adds the dimension the limiter cannot express: **consecutive FAILURES against
one account**, and a small hard budget for the one low-entropy secret this system has (the
emailed OTP code). It is a second mechanism rather than a wider profile because the two answer
different questions, and CLAUDE.md's "one way per problem" is satisfied by them not
overlapping: the limiter never looks at outcomes, and nothing here counts successes.

═══ LOCKOUT vs THROTTLING, AND WHY THIS IS A DECAYING THROTTLE ═══

OWASP's Authentication Cheat Sheet (github.com/OWASP/CheatSheetSeries,
`cheatsheets/Authentication_Cheat_Sheet.md`, read 2026-08-17) is clear that the counter
should attach to the ACCOUNT rather than the source address, because an IP-keyed counter is
defeated by any distributed attacker (the password budget is therefore keyed on account AND
source, under an account-wide ceiling — `PASSWORD_ACCOUNT_CEILING`). It describes lockout as
three parameters — threshold, observation window, duration — and mentions exponential
backoff starting at one second, and
it explicitly warns about the other side: a durable account lockout is a denial-of-service
primitive that anybody can aim at a known address. It suggests at most two or three
temporary lockouts before a permanent one.

NIST SP 800-63B (pages.nist.gov/800-63-4/sp800-63b, read 2026-08-17) puts a hard ceiling
under the same idea: a verifier SHALL limit consecutive failed attempts on one account to
no more than 100, and lower limits are permitted. It also names the mitigation for the DoS
side — an increasing wait rather than a hard stop — and requires rate limiting outright
whenever an authenticator output carries fewer than 64 bits of entropy, which is exactly
the OTP case below — and, since the OTP IS this product's second factor (D-170), the single
most important budget in this file.

**So the design here is: a decaying counter with an increasing delay, never a durable
lock.** AUTH-MIGRATION §2.3 already committed to this shape — "a durable lockout counter is
a denial-of-service primitive an attacker can aim at a known account" — and this module is
that decision implemented. Concretely:

* the counter lives in Redis with a TTL, so it decays on its own and there is nothing for
  an operator to unlock at 3am and nothing for an attacker to leave stuck;
* passing the threshold produces a 429 with `Retry-After`, not a disabled account, so the
  legitimate owner's next attempt after the window simply works;
* a SUCCESSFUL authentication clears the counter, which is what makes "consecutive" mean
  consecutive and is why a person who gets it right on the fourth try is never affected.

**Rejected: a `failed_attempts` column on `auth_credentials`.** It is the obvious
alternative and it is worse in both directions. It survives restarts, which sounds like a
feature and is the DoS: an attacker who wants an operator locked out at a known address can
achieve it permanently and we would have to build an unlock surface. And it is a row write
per failed password, on the one path an attacker controls the volume of.

**What Redis being down means, and why this one fails CLOSED.** `core/ratelimit.consume`
fails OPEN by default and that is right for it — a limiter outage must not 500 the
platform. This is the opposite case, and it takes the same `fail_open=False` escape hatch
`tenancy/signup.py` already uses for the same reason: with Redis gone, nothing else bounds
password guessing, and an authentication endpoint that is unavailable is a much smaller
incident than one that is unguarded. The other three surfaces in this repo that made this
choice made it identically, so the reader meets one policy rather than four.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final
from uuid import UUID

from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.redis import get_redis

log = get_logger(__name__)

#: Redis namespace. Distinct from `ratelimit.KEY_PREFIX` so the two mechanisms cannot
#: collide and so an operator reading `KEYS calevate:authn:*` sees exactly one thing.
KEY_PREFIX: Final = "calevate:authn:fail"


@dataclass(frozen=True, slots=True)
class Budget:
    """One failure budget: how many, over how long, and how long the penalty lasts."""

    name: str
    #: Consecutive failures tolerated before the next attempt is refused.
    threshold: int
    #: How long the counter survives without a new failure. Also the penalty duration,
    #: because a counter that has expired IS the lock being lifted — one number, one
    #: concept, nothing to keep in step.
    window_s: int


#: PASSWORD. Ten consecutive wrong passwords in fifteen minutes, per account per realm per
#: source (`reserve_password`; the account as a whole has `PASSWORD_ACCOUNT_CEILING`).
#:
#: Ten rather than five because the population is SMB owners on phones and a floor that
#: bites on a genuine typo run is a floor that generates support calls; ten rather than
#: NIST's ceiling of 100 because ten is meaningless to a person, and with an 8-character
#: floor on a single-factor client password (D-765) this budget is one of the controls
#: compensating for the departure from NIST's 15 (`policy.py`). Fifteen minutes
#: is the observation window AND the penalty: long enough that grinding costs an attacker
#: 40 guesses an hour, short enough that a locked-out owner is not phoning anybody.
PASSWORD_BUDGET: Final = Budget("password", threshold=10, window_s=900)

#: THE PASSWORD BUDGET ABOVE IS KEYED ON (account, source), AND THIS IS THE ACCOUNT'S OWN
#: CEILING. A counter on the account alone let anybody keep a known operator or owner
#: locked out from anywhere: ten wrong guesses every fifteen minutes, from any address,
#: and the real person met a 429 forever. OWASP's Authentication Cheat Sheet ("Account
#: Lockout") names exactly that DoS and the answer adopted here: the hard stop applies to
#: the source that is failing, so the owner signing in from their own connection is not
#: refused. What a distributed guesser spreads across many sources still meets this
#: per-account ceiling — 100 failures an hour, NIST SP 800-63B-4 §3.2.2's upper bound on
#: consecutive failures — and, before it, an increasing delay
#: (`reserve_password`'s returned count) that slows every guess on the account.
PASSWORD_ACCOUNT_CEILING: Final = Budget("password-account", threshold=100, window_s=3600)

#: EMAILED OTP — AND THIS PRODUCT'S ONLY SECOND FACTOR (D-170). Five guesses per account
#: per ten minutes.
#:
#: This one is the arithmetic that matters, because the secret is ~20 bits. Five guesses
#: against 900,000 codes is a 1-in-180,000 chance per challenge; the per-challenge
#: `auth_otp_challenges.attempts` ceiling bounds it again on the row, so an attacker who
#: could reset Redis still cannot spend more than `OTP_MAX_ATTEMPTS` on one code. Two
#: independent counters for one secret, which is what NIST's SHALL is asking for.
OTP_BUDGET: Final = Budget("otp", threshold=5, window_s=600)

#: Per-CHALLENGE ceiling, enforced on the row rather than in Redis. See `OTP_BUDGET`.
OTP_MAX_ATTEMPTS: Final = 5

#: PASSWORD-RESET REQUESTS. Five per address per realm per fifteen minutes, spent on the
#: known and the unknown path ALIKE (D-198).
#:
#: This counts requests rather than failures, which is why it is its own budget and not a
#: reuse of one above. It answers two questions at once and both of them need it:
#:
#:   * **the enumeration oracle.** `request_password_reset` used to spend a budget only when
#:     the address resolved to nobody, so a real address answered 202 forever and a fake one
#:     eventually answered 429. `pseudo_subject`'s docstring names that exact back door on
#:     the sign-in path — "an attacker could tell real addresses from fake ones by whether a
#:     burst of attempts eventually produced a 429" — and the reset path had it in the
#:     mirror image, which is worse: the reset form takes an address from a stranger by
#:     design, so nothing else on it had to be guessed first;
#:   * **the mail bomb.** Nothing else bounded how many reset emails one address could be
#:     sent. Eight requests produced eight emails, measured, and the caller-keyed request
#:     limiter above is the dimension a distributed attacker simply spreads across.
#:
#: **DELIBERATELY NOT `OTP_BUDGET`**, and this is the reason the budget is new rather than
#: reused. `OTP_BUDGET` is the five guesses an operator has against their own emailed
#: second factor. Spending it from an UNAUTHENTICATED route would mean five reset requests
#: aimed at an operator's address lock that operator out of finishing a sign-in for ten
#: minutes — turning a fix for an oracle into a remote denial of service against the admin
#: realm's only second factor. Separate keyspace, separate ceiling, no interaction.
#:
#: Fifteen minutes rather than ten so the penalty outlives the one-hour link it protects by
#: a useful fraction, and five rather than ten because asking for a reset is a deliberate
#: human act — nobody types their own address five times in a quarter of an hour except to
#: chase an email that a sixth request would not make arrive any faster.
RESET_BUDGET: Final = Budget("reset", threshold=5, window_s=900)

#: SELF-SERVE SIGNUP REQUESTS (D-703). `RESET_BUDGET`'s shape and reasons — a request from
#: a stranger's address, counted on the existing and the new arm alike, bounding mail to
#: one address — in its own keyspace so asking for a signup code cannot use up the
#: owner's password resets, nor the reverse.
SIGNUP_BUDGET: Final = Budget("signup", threshold=5, window_s=900)


def _key(budget: Budget, realm: str, subject_id: UUID) -> str:
    return f"{KEY_PREFIX}:{budget.name}:{realm}:{subject_id}"


def _refused(budget: Budget, retry_after_s: int) -> ProblemError:
    """The refusal, which deliberately does NOT say whether the account exists.

    Reached only for a subject that resolved, so on its face it is already an existence
    signal — which is why `service.py` never calls `reserve` before it has decided to spend
    an attempt, and why the unknown-subject path in `service.py` consumes a budget against
    a STABLE PSEUDO-SUBJECT derived from the identifier instead. Both paths therefore
    produce this same 429 at the same threshold, and the difference is unobservable.
    """
    return ProblemError(
        kind="transient",
        code="too_many_attempts",
        title="Too many attempts",
        detail="Too many failed attempts. Wait before trying again.",
        status=429,
        remediation=f"Try again in about {max(1, retry_after_s // 60)} minute(s).",
        headers={"Retry-After": str(retry_after_s)},
    )


#: Refuse when the budget is spent, otherwise count this attempt — in ONE server-side step.
#:
#: The alternative is a read (`GET`) before the verification and an `INCR` after it, which is
#: what this module did: every request in flight at the same moment reads the same count and
#: passes, so a burst of N concurrent guesses had all N verified against a budget of ten. The
#: distributed attacker the per-account budget exists for is exactly the caller who sends
#: them concurrently. Doing the comparison and the increment inside one script makes the
#: budget a reservation rather than a report, and it keeps the property the read-first shape
#: had: a REFUSED attempt is not counted, so a person who waits out a refusal is not pushed
#: further out by having asked.
#:
#: The TTL is set when the key is created and never refreshed (see `reserve`).
_RESERVE_LUA: Final = """
local current = tonumber(redis.call('GET', KEYS[1]) or '0')
if current >= tonumber(ARGV[1]) then
  return {0, redis.call('TTL', KEYS[1])}
end
local count = redis.call('INCR', KEYS[1])
if redis.call('TTL', KEYS[1]) < 0 then
  redis.call('EXPIRE', KEYS[1], ARGV[2])
end
return {1, count}
"""


async def reserve(budget: Budget, *, realm: str, subject_id: UUID) -> int:
    """Spend one attempt from this account's budget, or refuse if it is already spent.

    Called BEFORE the expensive verification, so a spent budget does not also buy the
    attacker 30ms of Argon2 on our CPU. Returns the count including this attempt, which is
    what `penalty_delay_s` prices if the attempt then fails; a success calls `clear`, which
    is what makes the threshold count CONSECUTIVE failures.

    The TTL is set once, when the counter is created, and not refreshed on later attempts:
    refreshing it would let a slow attacker hold an account locked indefinitely by failing
    once every fourteen minutes, which is the DoS this whole design is avoiding. It is set
    inside the same script as the `INCR`, so no process death between the two can leave an
    immortal counter — an account locked out forever.
    """
    key = _key(budget, realm, subject_id)
    try:
        admitted, value = await get_redis().eval(  # type: ignore[misc]
            _RESERVE_LUA, 1, key, str(budget.threshold), str(budget.window_s)
        )
    except Exception:
        # FAIL CLOSED. See the module docstring: with no counter, nothing bounds guessing,
        # and an authentication endpoint that is down beats one that is open.
        log.warning("authn_throttle_unavailable", extra={"budget": budget.name})
        raise _refused(budget, budget.window_s) from None
    if int(admitted):
        count = int(value)
        log.info(
            "authn_attempt_reserved",
            extra={
                "budget": budget.name,
                "realm": realm,
                "subject_id": str(subject_id),
                "count": count,
            },
        )
        return count
    log.warning(
        "authn_throttled",
        extra={"budget": budget.name, "realm": realm, "subject_id": str(subject_id)},
    )
    ttl = int(value)
    raise _refused(budget, ttl if ttl > 0 else budget.window_s)


async def clear(budget: Budget, *, realm: str, subject_id: UUID) -> None:
    """Forget this account's failures. Called on every SUCCESS.

    This is what makes the threshold count CONSECUTIVE failures. Without it the counter is
    a rolling total and a busy person who mistypes once a week eventually locks themselves
    out for reasons they cannot possibly connect to anything they did.

    A failure to clear is swallowed: the counter expires on its own, so the worst case is a
    person who was already authenticating successfully carrying a stale count for a few
    minutes. Raising here would turn a successful sign-in into an error.
    """
    try:
        await get_redis().delete(_key(budget, realm, subject_id))
    except Exception:
        log.warning("authn_throttle_unclearable", extra={"budget": budget.name})


#: Both password counters in one step: refuse if either is spent (reporting that one's
#: TTL), otherwise count the attempt on both. Same reservation semantics as
#: `_RESERVE_LUA`; a refused attempt is counted on neither.
_RESERVE_PASSWORD_LUA: Final = """
for i = 1, 2 do
  local current = tonumber(redis.call('GET', KEYS[i]) or '0')
  if current >= tonumber(ARGV[i * 2 - 1]) then
    return {0, redis.call('TTL', KEYS[i]), i}
  end
end
local counts = {}
for i = 1, 2 do
  counts[i] = redis.call('INCR', KEYS[i])
  if redis.call('TTL', KEYS[i]) < 0 then
    redis.call('EXPIRE', KEYS[i], ARGV[i * 2])
  end
end
return {1, counts[1], counts[2]}
"""


def password_key(realm: str, subject_id: UUID, source: str | None) -> str:
    """The (account, source) counter. The source is fingerprinted through the code key so
    Redis never holds a list of client addresses beside account ids (hard rule 6)."""
    from apps.api.authn.codes import code_fingerprint
    from apps.api.core.ratelimit import address_bucket

    caller = address_bucket(source) or "unknown"
    where = code_fingerprint(caller, domain="password-source").hex()[:32]
    return f"{_key(PASSWORD_BUDGET, realm, subject_id)}:{where}"


async def reserve_password(*, realm: str, subject_id: UUID, source: str | None) -> int:
    """Spend one password attempt for this account from this source, or refuse.

    Refused 429 when THIS source has used `PASSWORD_BUDGET` on the account, or when the
    account as a whole has reached `PASSWORD_ACCOUNT_CEILING`. Returns the attempt count
    `penalty_delay_s` prices on failure: this source's count, or the account's count in
    tens, whichever is higher — so failures spread across many sources still slow the next
    guess on the account.
    """
    keys = (
        password_key(realm, subject_id, source),
        _key(PASSWORD_ACCOUNT_CEILING, realm, subject_id),
    )
    try:
        result = await get_redis().eval(  # type: ignore[misc]
            _RESERVE_PASSWORD_LUA,
            2,
            *keys,
            str(PASSWORD_BUDGET.threshold),
            str(PASSWORD_BUDGET.window_s),
            str(PASSWORD_ACCOUNT_CEILING.threshold),
            str(PASSWORD_ACCOUNT_CEILING.window_s),
        )
    except Exception:
        log.warning("authn_throttle_unavailable", extra={"budget": PASSWORD_BUDGET.name})
        raise _refused(PASSWORD_BUDGET, PASSWORD_BUDGET.window_s) from None
    if int(result[0]):
        here, account = int(result[1]), int(result[2])
        log.info(
            "authn_attempt_reserved",
            extra={
                "budget": PASSWORD_BUDGET.name,
                "realm": realm,
                "subject_id": str(subject_id),
                "count": here,
                "account_count": account,
            },
        )
        return max(here, account // 10)
    spent = PASSWORD_BUDGET if int(result[2]) == 1 else PASSWORD_ACCOUNT_CEILING
    log.warning(
        "authn_throttled",
        extra={"budget": spent.name, "realm": realm, "subject_id": str(subject_id)},
    )
    ttl = int(result[1])
    raise _refused(spent, ttl if ttl > 0 else spent.window_s)


async def clear_password(*, realm: str, subject_id: UUID, source: str | None) -> None:
    """A correct password: forget this source's failures and the account's. Swallowed on
    failure for `clear`'s reason."""
    try:
        await get_redis().delete(
            password_key(realm, subject_id, source),
            _key(PASSWORD_ACCOUNT_CEILING, realm, subject_id),
        )
    except Exception:
        log.warning("authn_throttle_unclearable", extra={"budget": PASSWORD_BUDGET.name})


def pseudo_subject(realm: str, identifier: str) -> UUID:
    """A stable, non-existent subject id for an identifier that resolved to nobody.

    THE POINT IS THAT AN UNKNOWN ACCOUNT IS THROTTLED EXACTLY LIKE A KNOWN ONE. If the
    unknown path skipped the counter, an attacker could tell real addresses from fake ones
    by whether a burst of attempts eventually produced a 429 — the enumeration oracle
    reappearing through the side door, after `subjects.py` shut the front one and
    `hashing.py` equalised the timing.

    Derived rather than random so the same unknown address maps to the same counter across
    requests and processes, and derived through the CODE KEY so the Redis keyspace does not
    become a list of attempted email addresses in plaintext (hard rule 6 applies to
    everything that leaves the process, and Redis is outside it).
    """
    from apps.api.authn.codes import code_fingerprint

    digest = code_fingerprint(identifier.strip().lower(), domain=f"pseudo-subject:{realm}")
    return UUID(bytes=digest[:16])


def penalty_delay_s(count: int) -> float:
    """How long to wait after a failure, given how many there have been.

    OWASP's cheat sheet names exponential backoff starting at one second as an alternative
    to lockout; NIST names an increasing wait as the way to reduce the chance of locking a
    legitimate claimant out. This is that curve, and it is CAPPED, because the delay is
    served by holding an asyncio task open — an uncapped one would let an attacker convert
    failed guesses into pinned server-side coroutines, which is a slow-loris with extra
    steps.

    The first two failures cost nothing at all: those are typos, and a person who mistypes
    their password should not experience the site getting slower.
    """
    if count <= 2:
        return 0.0
    return min(2.0 ** (count - 2), 8.0)


__all__ = [
    "OTP_BUDGET",
    "OTP_MAX_ATTEMPTS",
    "PASSWORD_ACCOUNT_CEILING",
    "PASSWORD_BUDGET",
    "RESET_BUDGET",
    "SIGNUP_BUDGET",
    "Budget",
    "clear",
    "clear_password",
    "password_key",
    "penalty_delay_s",
    "pseudo_subject",
    "reserve",
    "reserve_password",
]
