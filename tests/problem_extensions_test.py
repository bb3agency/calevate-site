"""Typed problem+json extension members (RFC 9457 §3.2): the one way a problem carries data
beside its sentence (`core.errors.ProblemExtension`), published in the OpenAPI document so
the generated client types it."""

from __future__ import annotations

import uuid
from typing import ClassVar

import pytest
from apps.api.core.errors import (
    PROBLEM_EXTENSIONS,
    ProblemError,
    ProblemExtension,
    problem_responses,
)
from apps.api.follow_ups.service import FollowUpChanged, FollowUpInvalid
from apps.api.main import app


class _Holder(ProblemExtension):
    """A test-only extension with optional members, one set at a time."""

    code: ClassVar[str] = "w3p_holder_named"
    status: ClassVar[int] = 422

    agent_id: uuid.UUID | None = None
    inbound_line_id: uuid.UUID | None = None
    campaign_id: uuid.UUID | None = None


def test_members_sit_at_the_top_level_and_absent_ones_are_left_out() -> None:
    campaign = uuid.uuid4()
    body = ProblemError.business_rule(
        "w3p_holder_named",
        "Named.",
        extensions=_Holder(campaign_id=campaign),
    ).as_problem()
    assert body["campaign_id"] == str(campaign)
    assert "inbound_line_id" not in body and "agent_id" not in body
    assert body["type"].endswith("/w3p_holder_named")
    assert body["remediation"]


def test_an_extension_is_refused_on_a_problem_it_does_not_extend() -> None:
    with pytest.raises(ValueError):
        ProblemError.business_rule("something_else", "No.", extensions=_Holder())
    with pytest.raises(ValueError):
        ProblemError.conflict("w3p_holder_named", "No.", extensions=_Holder())


def test_an_extension_may_not_reuse_a_member_every_problem_has() -> None:
    with pytest.raises(TypeError):

        class _Shadow(ProblemExtension):
            code: ClassVar[str] = "w3p_shadow"
            status: ClassVar[int] = 422
            detail: str

    with pytest.raises(TypeError):

        class _Again(ProblemExtension):
            code: ClassVar[str] = "w3p_holder_named"
            status: ClassVar[int] = 422
            other_id: str | None = None

    assert PROBLEM_EXTENSIONS["w3p_holder_named"] is _Holder


def test_a_route_declares_each_problem_under_its_own_status() -> None:
    declared = problem_responses(FollowUpInvalid, FollowUpChanged, _Holder)
    assert set(declared) == {409, 422}
    refs = declared[422]["content"]["application/problem+json"]["schema"]["oneOf"]
    assert refs == [
        {"$ref": "#/components/schemas/FollowUpInvalid"},
        {"$ref": "#/components/schemas/_Holder"},
    ]


def test_the_openapi_document_types_the_refusal_for_the_client() -> None:
    spec = app.openapi()
    schemas = spec["components"]["schemas"]
    assert "ProblemBody" in schemas
    invalid = schemas["FollowUpInvalid"]
    assert invalid["allOf"][0] == {"$ref": "#/components/schemas/ProblemBody"}
    assert set(invalid["allOf"][1]["properties"]) == {"problems"}
    post = spec["paths"]["/v1/follow-ups/{follow_up_id}/publish"]["post"]
    refs = post["responses"]["422"]["content"]["application/problem+json"]["schema"]["oneOf"]
    assert {"$ref": "#/components/schemas/FollowUpInvalid"} in refs
