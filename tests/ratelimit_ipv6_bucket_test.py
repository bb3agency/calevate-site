"""One IPv6 caller is one /64, on every per-address limit.

A subscriber is handed at least a /64 and may source a request from any address in it, so
a limiter keyed on the exact IPv6 address gave one caller 2^64 buckets: the per-caller
request limit, the per-source password budget and the per-address signup quota were each
escaped by changing the low 64 bits.
"""

from __future__ import annotations

import uuid

import pytest
from apps.api.authn import throttle
from apps.api.core.errors import ProblemError
from apps.api.core.middleware import RateLimitMiddleware
from apps.api.core.ratelimit import address_bucket
from apps.api.tenancy import signup


def _random_host(prefix: str) -> str:
    """A different address inside the same /64 on every call."""
    low = uuid.uuid4().int & ((1 << 64) - 1)
    groups = [f"{(low >> shift) & 0xFFFF:x}" for shift in (48, 32, 16, 0)]
    return f"{prefix}:{':'.join(groups)}"


def test_ipv6_addresses_in_one_64_are_one_caller() -> None:
    a = _random_host("2001:db8:aa:1")
    b = _random_host("2001:db8:aa:1")
    assert a != b
    assert address_bucket(a) == address_bucket(b) == "2001:db8:aa:1::"


def test_neighbouring_64s_stay_apart() -> None:
    assert address_bucket("2001:db8:aa:1::5") != address_bucket("2001:db8:aa:2::5")


def test_ipv4_and_mapped_ipv4_are_the_address_itself() -> None:
    assert address_bucket("203.0.113.7") == "203.0.113.7"
    assert address_bucket("::ffff:203.0.113.7") == "203.0.113.7"
    assert address_bucket("203.0.113.7") != address_bucket("203.0.113.8")


def test_none_and_garbage_pass_through() -> None:
    assert address_bucket(None) is None
    assert address_bucket("not-an-address") == "not-an-address"


def test_request_limiter_counts_a_64_as_one_caller() -> None:
    limiter = RateLimitMiddleware(app=None)  # type: ignore[arg-type]
    scope = {"client": ("127.0.0.1", 1234), "path": "/v1/auth/client/login"}
    first = limiter._address_subject(scope, {"cf-connecting-ip": _random_host("2001:db8:bb:9")})
    second = limiter._address_subject(scope, {"cf-connecting-ip": _random_host("2001:db8:bb:9")})
    assert first == second == "ip:2001:db8:bb:9::"


def test_password_budget_counts_a_64_as_one_source() -> None:
    subject = uuid.uuid4()
    first = throttle.password_key("client", subject, _random_host("2001:db8:cc:3"))
    second = throttle.password_key("client", subject, _random_host("2001:db8:cc:3"))
    other = throttle.password_key("client", subject, _random_host("2001:db8:cc:4"))
    assert first == second
    assert first != other


@pytest.mark.asyncio
async def test_signup_quota_is_not_escaped_by_rotating_inside_a_64(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(signup, "SIGNUPS_PER_IP_PER_HOUR", 2)
    prefix = f"2001:db8:{uuid.uuid4().int % 0xFFFF:x}:7"
    for _ in range(2):
        await signup.assert_signup_quota(user_id=uuid.uuid4(), ip=_random_host(prefix))
    with pytest.raises(ProblemError) as refused:
        await signup.assert_signup_quota(user_id=uuid.uuid4(), ip=_random_host(prefix))
    assert refused.value.code == "rate_limited"
