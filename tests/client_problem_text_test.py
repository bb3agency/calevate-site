"""What a client reads in a refusal names nothing behind the product and no internal.

Two halves, because a refusal's words come from two places:

- **Literals at the raise site.** Every rendered string `plain_language_guard_test` finds
  (keywords and the constructors' positional sentences alike) is checked for the names in
  `whyb_shared/backstage_words.json` (D-679). The files allowed to name them are the
  operator ones below, each with a count that may fall and may never rise.
- **Text assembled at run time.** `core/client_copy.for_client`, applied by
  `core/errors.problem_response`, replaces a client-path refusal that carries one of those
  names, an ID or a `snake_case` machine name. Exercised here through a real app, so a
  renderer that stops calling it fails.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Literal

import pytest
from apps.api.core.client_copy import backstage_words, for_client, is_client_path, leak_in
from apps.api.core.errors import InvalidStatusTransitionError, ProblemError, install_error_handlers
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel
from tests.plain_language_guard_test import (
    POSITIONAL_TEXT,
    REPO_ROOT,
    SCAN_ROOTS,
    messages_in,
    rendered_messages,
)

#: Files whose refusals are read by an operator, or by a client only through the run-time
#: replacement above. Each count is what the file holds today and may only fall.
_OPERATOR_AUDIENCE: dict[str, int] = {
    # The admin console and its own settings screens.
    "apps/api/ops/config_controls.py": 2,
    "apps/api/ops/config_service.py": 3,
    "apps/api/ops/voice_comparison_routes.py": 2,
    # Our call loop's hosting account, driven only from the admin engine panel and its secret
    # sync job; `engine/loop_health` catches these before a dial can surface them. Two are
    # `LoopNotRestartedError`'s, which only that job and the panel's Sync secret raise.
    "apps/api/engine/pipecat_cloud.py": 17,
    # Shared by an admin button and a client publish: the admin needs the key's name to
    # fix it; on a client path the run-time replacement says "contact us" instead.
    "apps/api/agents/own_model.py": 1,
    "apps/api/reliability/engine_actions.py": 1,
    # The OPERATOR half of `_ASSIST_REMEDIATION`; its audience lives in the key.
    "apps/workers/extraction.py": 3,
}


def _naming_files() -> dict[str, int]:
    pattern = backstage_words()
    counts: dict[str, int] = {}
    for message in rendered_messages():
        if pattern.search(message.text):
            counts[message.file] = counts.get(message.file, 0) + 1
    return counts


# ============================================================================
# raise sites
# ============================================================================


def test_no_raise_site_names_what_runs_behind_the_product() -> None:
    over = [
        f"{file}: {count} message(s) name a provider or console, budget "
        f"{_OPERATOR_AUDIENCE.get(file, 0)}"
        for file, count in sorted(_naming_files().items())
        if count > _OPERATOR_AUDIENCE.get(file, 0)
    ]
    assert not over, (
        "A refusal a client can read names something behind the product (D-679). Say what "
        "happened in the reader's terms instead:\n" + "\n".join(over)
    )


def test_an_operator_budget_falls_with_the_file() -> None:
    """A budget above the count is slack the next bad sentence would spend."""
    counts = _naming_files()
    slack = {
        file: (budget, counts.get(file, 0))
        for file, budget in _OPERATOR_AUDIENCE.items()
        if counts.get(file, 0) < budget
    }
    assert not slack, f"lower these budgets to the count: {slack}"


def test_not_found_names_a_thing_rather_than_a_sentence_or_a_key() -> None:
    """`not_found(what)` renders "{what} not found" and "We could not find that {what}":
    a sentence or a `snake_case` key there reads as nonsense on the screen."""
    bad: list[str] = []
    for root in SCAN_ROOTS:
        for path in sorted((REPO_ROOT / root).rglob("*.py")):
            if path.name.endswith("_test.py"):
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "not_found"
                    and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)
                ):
                    what = node.args[0].value
                    if "_" in what or what.endswith(".") or len(what.split()) > 4:
                        bad.append(
                            f"{path.relative_to(REPO_ROOT).as_posix()}:{node.lineno} {what!r}"
                        )
    assert not bad, "\n".join(bad)


def test_a_positional_sentence_is_read_like_a_keyword_one() -> None:
    source = (
        "def f() -> None:\n"
        '    raise ProblemError.business_rule("x", "Send load_shed_mode to Sarvam.")\n'
        '    raise ProblemError.not_found("phone_number")\n'
    )
    found = {(m.key, m.text) for m in messages_in(source, "apps/api/probe.py")}
    assert ("detail", "Send load_shed_mode to Sarvam.") in found
    assert ("title", "phone_number") in found
    assert set(POSITIONAL_TEXT) >= {"business_rule", "conflict", "not_found"}


def test_the_list_leaves_out_services_a_business_connects_itself() -> None:
    """A client connects its own Google Calendar, WhatsApp and Razorpay and must be able
    to read their names in a refusal about them."""
    pattern = backstage_words()
    for own in ("Google Sheets", "WhatsApp", "Meta", "Razorpay"):
        assert not pattern.search(f"Connect {own} first."), own
    for ours in ("ThinnestAI", "Bolna", "Plivo", "Sarvam", "Gemini", "Cartesia", "GPT-OSS 120B"):
        assert pattern.search(f"{ours} did not answer."), ours


# ============================================================================
# the run-time net
# ============================================================================


@pytest.mark.parametrize(
    ("text", "leak"),
    [
        ("Bolna /v2/agent returned an agent without an id.", "backstage_name"),
        ("Install the Cartesia API key in the ops console.", "backstage_name"),
        ("Call 01936f6e-8b1d-7c2a-9d55-0a1b2c3d4e5f was not found.", "id"),
        ("The code engine_bad_response came back.", "machine_name"),
        ("Status has to be one of: new, in_progress.", "machine_name"),
    ],
)
def test_a_leak_is_named_by_its_class(text: str, leak: str) -> None:
    assert leak_in(text) == leak


@pytest.mark.parametrize(
    "text",
    [
        "We could not read price_list.pdf.",
        "Send it to asha_k@shop.in instead.",
        "Add a mapping from `phone_number` to your form's name.",
        "Connect Google Sheets first, then try again.",
        "Password needs to be at least 12 characters.",
    ],
)
def test_ordinary_words_are_left_alone(text: str) -> None:
    assert leak_in(text) is None


def test_the_realm_decides_the_reader() -> None:
    assert is_client_path("/v1/agents/abc/publish")
    assert is_client_path("/v1/public/rate-card")
    assert not is_client_path("/v1/admin/clients")
    assert not is_client_path("/v1/ops/config")
    assert not is_client_path("/v1/auth/admin/sign-in")
    assert not is_client_path("/hooks/v1/bolna")
    assert not is_client_path("/v1/worker/engine-actions/x")


def test_a_leaking_field_message_is_replaced_and_keeps_its_field() -> None:
    body = {
        "kind": "validation",
        "title": "Check what you entered",
        "detail": "Fix what is listed here.",
        "remediation": "Fix what is listed here, then try again.",
        "fields": [{"field": "body.status", "message": "Use in_progress or done."}],
    }
    out, leak = for_client(body, "/v1/leads/x")
    assert leak == "machine_name"
    assert out["fields"] == [{"field": "body.status", "message": "Check this and try again."}]
    assert out["detail"] == "Fix what is listed here."


class Choice(BaseModel):
    status: Literal["new", "in_progress"]


def _app() -> TestClient:
    app = FastAPI()
    install_error_handlers(app)

    def vendor_failure() -> None:
        raise ProblemError(
            kind="dependency",
            code="engine_bad_response",
            title="Voice engine returned an unusable response",
            detail="The voice platform answered in a shape we could not read.",
            remediation="Bolna /v2/agent returned an agent without an id.",
        )

    app.add_api_route("/v1/agents/publish", vendor_failure, methods=["POST"])
    app.add_api_route("/v1/admin/agents/publish", vendor_failure, methods=["POST"])

    def missing() -> None:
        raise ProblemError.not_found("phone_number")

    app.add_api_route("/v1/numbers/move", missing, methods=["POST"])

    def transition() -> None:
        raise InvalidStatusTransitionError("campaign", "in_progress", "draft_review")

    app.add_api_route("/v1/campaigns/move", transition, methods=["POST"])

    def choose(body: Choice) -> None:
        return None

    app.add_api_route("/v1/leads/choose", choose, methods=["POST"])
    return TestClient(app)


def test_a_vendor_diagnostic_never_reaches_a_client_and_still_reaches_an_operator() -> None:
    client = _app()
    seen = client.post("/v1/agents/publish").json()
    assert seen["type"].endswith("/engine_bad_response"), "the code the screen switches on"
    for key in ("title", "detail", "remediation"):
        assert leak_in(seen[key]) is None, seen[key]
    assert "contact us" in seen["remediation"]

    operator = client.post("/v1/admin/agents/publish").json()
    assert "Bolna" in operator["remediation"]


def test_a_key_as_a_noun_is_replaced_by_a_plain_not_found() -> None:
    seen = _app().post("/v1/numbers/move").json()
    assert seen["title"] == "Not found"
    assert "phone_number" not in str(seen)


def test_stored_statuses_are_said_in_words() -> None:
    seen = _app().post("/v1/campaigns/move").json()
    assert seen["detail"] == "A campaign cannot go from in progress to draft review."


def test_a_choice_list_in_a_validation_message_is_said_in_words() -> None:
    seen = _app().post("/v1/leads/choose", json={"status": "won"}).json()
    assert seen["fields"][0]["message"] == "Status has to be one of: new or in progress."
    assert seen["detail"] == seen["fields"][0]["message"]


def test_the_data_file_is_where_the_names_live() -> None:
    path = REPO_ROOT / "packages/shared/src/whyb_shared/backstage_words.json"
    assert path.is_file()
    assert Path(path).read_text(encoding="utf-8").count('"_about"') == 1
