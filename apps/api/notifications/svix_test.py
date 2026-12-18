"""Svix signature checks against Svix's own published example (D-1130)."""

from __future__ import annotations

from apps.api.notifications import svix

# docs.svix.com/receiving/verifying-payloads/how-manual, read 18 Dec 2026.
DOC_SECRET = "whsec_plJ3nmyCDGBKInavdOK15jsl"
DOC_ID = "msg_loFOjxBNrRLzqYUf"
DOC_TIMESTAMP = "1731705121"
DOC_BODY = b'{"event_type":"ping","data":{"success":true}}'
DOC_SIGNATURE = "v1,rAvfW3dJ/X/qxhsaXPOyyCGmRKsaKWcsNccKXlIktD0="


def _verify(**overrides: object) -> svix.Verdict:
    args: dict[str, object] = {
        "secret": DOC_SECRET,
        "msg_id": DOC_ID,
        "timestamp": DOC_TIMESTAMP,
        "signature": DOC_SIGNATURE,
        "body": DOC_BODY,
        "now": float(DOC_TIMESTAMP) + 10,
    }
    args.update(overrides)
    return svix.verify(**args)  # type: ignore[arg-type]


def test_the_published_example_verifies() -> None:
    assert _verify() == "ok"
    assert (
        svix.sign(secret=DOC_SECRET, msg_id=DOC_ID, timestamp=int(DOC_TIMESTAMP), body=DOC_BODY)
        == DOC_SIGNATURE
    )


def test_one_changed_byte_of_body_fails() -> None:
    assert _verify(body=DOC_BODY.replace(b"true", b"True")) == "mismatch"


def test_a_signature_from_another_secret_fails() -> None:
    other = svix.sign(
        secret="whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw",
        msg_id=DOC_ID,
        timestamp=int(DOC_TIMESTAMP),
        body=DOC_BODY,
    )
    assert _verify(signature=other) == "mismatch"


def test_more_than_five_minutes_either_way_is_stale() -> None:
    at = float(DOC_TIMESTAMP)
    assert _verify(now=at + svix.TOLERANCE_S) == "ok"
    assert _verify(now=at + svix.TOLERANCE_S + 1) == "stale"
    assert _verify(now=at - svix.TOLERANCE_S - 1) == "stale"


def test_any_one_of_several_signatures_may_match() -> None:
    other = svix.sign(
        secret="whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw",
        msg_id=DOC_ID,
        timestamp=int(DOC_TIMESTAMP),
        body=DOC_BODY,
    )
    assert _verify(signature=f"{other} {DOC_SIGNATURE}") == "ok"
    assert _verify(signature=f"{DOC_SIGNATURE} {other}") == "ok"


def test_only_version_one_counts() -> None:
    assert _verify(signature=DOC_SIGNATURE.replace("v1,", "v2,")) == "mismatch"
    assert _verify(signature=DOC_SIGNATURE.removeprefix("v1,")) == "mismatch"


def test_missing_or_odd_headers_are_malformed() -> None:
    assert _verify(msg_id=None) == "malformed"
    assert _verify(timestamp=None) == "malformed"
    assert _verify(signature="") == "malformed"
    assert _verify(timestamp="17317e5121") == "malformed"
    assert _verify(timestamp="1" * 13) == "malformed"


def test_no_usable_secret_is_its_own_answer() -> None:
    assert _verify(secret=None) == "no_secret"
    assert _verify(secret="") == "no_secret"
    assert _verify(secret="whsec_not base64!") == "no_secret"
    # The bare base64 part works as well as the prefixed form.
    assert _verify(secret=DOC_SECRET.removeprefix("whsec_")) == "ok"
