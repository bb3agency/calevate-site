"""A proposal made while Pip was on is not finished after the owner turns Pip off: the
approve and confirm routes refuse it, and the change is not made."""

from __future__ import annotations

import pytest
from apps.api.copilot.jobs_test import _client, _dnc_count, _headers, _stage_dnc
from tests.api_security_test import _make_tenant
from tests.pip_consent_test import CONSENT, WITHDRAW, _accept_body, azure_leg  # noqa: F401


@pytest.mark.usefixtures("azure_leg")
async def test_an_approval_waiting_when_pip_is_turned_off_is_refused_and_changes_nothing() -> None:
    tenant_id, slug, token = await _make_tenant()
    staged = await _stage_dnc(tenant_id, token)
    headers = _headers(token, slug)
    async with _client() as http:
        assert (await http.post(CONSENT, headers=headers, json=_accept_body())).status_code < 300
        assert (await http.post(WITHDRAW, headers=headers)).status_code == 201
        refused = await http.post(
            f"/v1/copilot/approvals/{staged.action_id}/approve", headers=headers
        )
        confirm = await http.post("/v1/copilot/confirm", headers=headers, json={"token": "x"})
    assert refused.status_code == 403, refused.text
    assert refused.json()["type"].endswith("/copilot_consent_required")
    assert confirm.status_code == 403 and confirm.json()["type"].endswith(
        "/copilot_consent_required"
    )
    assert await _dnc_count(tenant_id) == 0


async def test_a_pip_plan_is_not_approved_after_pip_is_turned_off() -> None:
    """FAILS IF: the plan card's own Approve (`/v1/copilot/plans/{id}/approve`) finishes a
    plan Pip made after the owner turned Pip off, which the confirm and approvals doors
    refuse. A plan a screen made is not Pip's and still approves."""
    from apps.api.copilot.plans_test import _build, _leads, _plan
    from apps.api.copilot.write_tools_test import _user_of

    tenant_id, slug, token = await _make_tenant()
    leads = [str(i) for i in await _leads(tenant_id, 2)]
    pips = await _build(
        tenant_id, _user_of(token), {"lead_ids": leads, "action": "status", "status": "hot"}
    )
    headers = _headers(token, slug)
    async with _client() as http:
        assert (await http.post(CONSENT, headers=headers, json=_accept_body())).status_code < 300
        assert (await http.post(WITHDRAW, headers=headers)).status_code == 201
        refused = await http.post(
            f"/v1/copilot/plans/{pips.id}/approve",
            headers=headers,
            json={"plan_hash": pips.plan_hash},
        )
        assert refused.status_code == 403, refused.text
        assert refused.json()["type"].endswith("/copilot_consent_required")
        assert (await _plan(tenant_id, pips.id)).status == "proposed"

        screens = await http.post(
            "/v1/copilot/plans",
            headers=headers,
            json={
                "tool": "leads_bulk_update",
                "args": {"lead_ids": leads, "action": "status", "status": "hot"},
            },
        )
        assert screens.status_code == 201, screens.text
        approved = await http.post(
            f"/v1/copilot/plans/{screens.json()['id']}/approve",
            headers=headers,
            json={"plan_hash": screens.json()["plan_hash"]},
        )
        assert approved.status_code == 200, approved.text
