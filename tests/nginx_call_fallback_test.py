"""Plivo's last answer when voice-runtime is not there.

Both the answer address and its fallback are voice-runtime's, so a call that rang while it restarted
got no document at all and dropped. nginx answers the fallback itself then, with the busy line
voice-runtime gives a caller it cannot take.
"""

from __future__ import annotations

import re

from carrier_routes import _HANG_UP
from tests.nginx_hooks_vhost_test import _block_for


def _location(named: str) -> str:
    block = _block_for("hooks.")
    found = re.search(rf"location {re.escape(named)} \{{(.*?)\n    \}}", block, re.S)
    assert found is not None, f"no location {named} on the hooks vhost"
    return found.group(1)


def test_a_fallback_nobody_is_there_for_is_answered_by_nginx() -> None:
    asked = _location("= /hooks/v1/carrier/plivo/answer-fallback")
    assert "proxy_pass http://whyb_hooks;" in asked
    assert "proxy_intercept_errors on;" in asked
    # A request without Plivo's signature (401) is still refused by the service.
    assert re.search(r"error_page 502 503 504 =200 @carrier_fallback_document;", asked)
    waits = re.search(r"proxy_read_timeout (\d+)s;", asked)
    assert waits is not None and int(waits.group(1)) <= 5
    # The address carries our key, which the error log would quote whole.
    assert "error_log /var/log/nginx/error.log crit;" in asked


def test_it_says_what_our_own_service_says() -> None:
    said = re.search(r"return 200 '(.*)';", _location("@carrier_fallback_document"))
    assert said is not None and said.group(1) == _HANG_UP
    assert "default_type application/xml;" in _location("@carrier_fallback_document")
