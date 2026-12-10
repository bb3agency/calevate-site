"""`calevate_shared.plivo_signature` against the vectors Plivo publishes for its own validator
(plivo-python `tests/resources/test_signature.py` at 963885bb8f1109eef91fc0bd0b80810d949367b6)."""

from __future__ import annotations

import pytest
from calevate_shared.plivo_signature import signed_by, signed_string

NONCE = "12345678901234567890"
TOKEN = "test-auth-token"
POSTED = {"CallUUID": "abc", "From": "14155550100"}

VECTORS = [
    (
        "GET",
        "https://example.com/answer?b=2&a=1",
        None,
        "HluExHgAFlS85zbkyPGdu74LyNEfFDqs60mE34TFbdQ=",
    ),
    (
        "POST",
        "https://example.com/answer?b=2&a=1",
        POSTED,
        "ZzLkHpmvSRaYNUSnpb5wXY5X9Y+RD572Fu5BPX8nVsM=",
    ),
    ("POST", "http://example.com/answer", POSTED, "Fu/TqrInsE+jdOWvNgZVOs71Yq4gJ/JCzPUoDNA4pF8="),
    (
        "GET",
        "wss://example.com/media/stream?tenant=42&env=prod",
        None,
        "Ni6eSQI9zg/LjUt95Nlt5nTYA7FpL6CQuY2F+Yy3jyc=",
    ),
    ("GET", "wss://example.com/media/stream", None, "paNuAIW+AAlyCT4lFH8ZrCvzj3gkNuvrX0r877mN3nM="),
    (
        "GET",
        "ws://example.com/media/stream?tenant=42&env=prod",
        None,
        "De3cjnXuPrS4pSTyrva6wFEYh9CpRgvlyaQ1gct9auo=",
    ),
    ("GET", "ws://example.com/media/stream", None, "jix7ENJwUDNYvxC3AU548c2sk/+8ZDdTt+sFPs1+jg4="),
    (
        "GET",
        "wss://example.com/s?name=Jos%C3%A9",
        None,
        "j0fffZVummAvqXtvGPkEVhnNDmDeFaTPXDP4CedUaow=",
    ),
    ("GET", "wss://example.com/s?a=2&a=1", None, "L3nTXJ+EYdX1+hp/Zmyki567JbD+y0J4G3FyU24D0nM="),
    ("GET", "wss://example.com/s?a=2&a=3", None, "L3nTXJ+EYdX1+hp/Zmyki567JbD+y0J4G3FyU24D0nM="),
    (
        "POST",
        "https://example.com/answer?a=2&a=1",
        POSTED,
        "t1DwgD2WYK82ZVMDyYtajnAuGvefKL6IYWnlK8Ry5jI=",
    ),
    (
        "GET",
        "wss://example.com/my%20stream/ws?id=1",
        None,
        "5hGH/IknEopkorKviPg1OTVLJvkZ/oqs3GBHF9Si4mw=",
    ),
    ("GET", "wss://example.com/caf%C3%A9", None, "mispoT1dAorWDPXcJvWI5ogE/6nWutLBytMtzXAwP28="),
]


@pytest.mark.parametrize(("method", "url", "params", "expected"), VECTORS)
def test_plivos_published_vectors(
    method: str, url: str, params: dict[str, str] | None, expected: str
) -> None:
    assert signed_by(TOKEN, method=method, url=url, nonce=NONCE, presented=expected, params=params)


def test_a_signature_made_with_another_token_is_refused() -> None:
    assert not signed_by(
        "other-auth-token",
        method="GET",
        url="wss://example.com/media/stream",
        nonce=NONCE,
        presented="paNuAIW+AAlyCT4lFH8ZrCvzj3gkNuvrX0r877mN3nM=",
    )


def test_any_one_of_the_rotated_signatures_is_enough() -> None:
    assert signed_by(
        TOKEN,
        method="GET",
        url="wss://example.com/media/stream",
        nonce=NONCE,
        presented="bm90LXRoZS1zaWduYXR1cmU=,paNuAIW+AAlyCT4lFH8ZrCvzj3gkNuvrX0r877mN3nM=",
    )


@pytest.mark.parametrize(
    ("token", "nonce", "presented"),
    [
        ("", NONCE, "x"),
        (TOKEN, "", "paNuAIW+AAlyCT4lFH8ZrCvzj3gkNuvrX0r877mN3nM="),
        (TOKEN, NONCE, ""),
    ],
)
def test_nothing_missing_is_taken_as_signed(token: str, nonce: str, presented: str) -> None:
    assert not signed_by(
        token, method="GET", url="wss://example.com/media/stream", nonce=nonce, presented=presented
    )


def test_the_string_signed_has_the_shape_plivos_page_shows() -> None:
    """The page's own example: the URL, a dot, then the fields sorted by name."""
    assert (
        signed_string(
            "POST",
            "https://example.com/abcd?foo=bar",
            {"Digits": "1234", "To": "+15555555555", "From": "+15551111111"},
        )
        == "https://example.com/abcd?foo=bar.Digits1234From+15551111111To+15555555555"
    )
