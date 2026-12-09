"""The two signup ticks, as the signup form sends them.

Built from `GET /v1/public/signup-terms`'s own builder, so a test signs up with exactly
what the form is served and a new document version needs no edit here.
"""

from __future__ import annotations

from typing import Any

from apps.api.tenancy.signup import SignupTerms
from apps.api.tenancy.signup_routes import signup_terms_out


def signup_terms_body() -> dict[str, Any]:
    """`agreements` and `pledge`, every document and the pledge at their current versions."""
    served = signup_terms_out()
    return {
        "agreements": {
            "documents": [{"slug": d.slug, "version": d.version} for d in served.documents],
            "statement_version": served.acceptance_statement_version,
        },
        "pledge": {"version": served.pledge_version, "text_sha256": served.pledge_text_sha256},
    }


def signup_terms() -> SignupTerms:
    """The same ticks for a direct `create_self_serve_tenant` call."""
    served = signup_terms_out()
    return SignupTerms(
        documents=tuple((d.slug, d.version) for d in served.documents),
        statement_version=served.acceptance_statement_version,
        pledge_version=served.pledge_version,
        pledge_text_sha256=served.pledge_text_sha256,
    )
