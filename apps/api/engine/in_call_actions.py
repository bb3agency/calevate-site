"""Our in-call actions as every engine is given them: the definitions, our rules for them, and
the shapes an engine's answer is read into.

What crosses out of this package is OURS: `VendorAction` and `LiveCall` carry ids, our own url
and the customer's number for matching, never a vendor error sentence. Each engine's client
(`bolna_actions`, `pipecat_actions`, behind `in_call_client`) turns these into its own wire.

WHICH CALL. Every body of ours carries the call it was made on as `call_id`, filled by the
engine, never the model, so a caller cannot talk the agent into a different value.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Final

from apps.api.core.errors import ProblemError

#: The header our actions carry; the value is ours and per agent.
SECRET_HEADER: Final = "X-Agent-Secret"

#: The body field naming the call an action was made on, and the placeholder an engine fills it
#: from. Not a declared parameter: the model never sees it.
CALL_ID_FIELD: Final = "call_id"
CALL_ID_PLACEHOLDER: Final = "{{call.id}}"
#: A header naming the same call, for an engine that sends one.
CALL_ID_HEADER: Final = "X-Call-Id"


@dataclass(frozen=True, slots=True)
class ActionParam:
    name: str
    description: str
    required: bool


@dataclass(frozen=True, slots=True)
class ActionDefinition:
    """One action as we want it to exist on the engine. The platform's own actions carry
    platform text only; a client's (D-700) carries their description, which
    `reliability/engine_actions.client_definitions` ends with platform text."""

    name: str
    description: str
    url: str
    parameters: tuple[ActionParam, ...]
    #: What the agent says while the action runs, on calls.
    speak_before: str | None = None
    #: A client's action (D-700).
    client: bool = False

    def body_template(self) -> str:
        """A JSON object of every parameter, each placeholder quoted, plus the call it was made
        on."""
        return json.dumps(
            {
                CALL_ID_FIELD: CALL_ID_PLACEHOLDER,
                **{p.name: "{{" + p.name + "}}" for p in self.parameters},
            }
        )


#: Checked before the engine is asked, because a refusal that names only its class cannot be
#: acted on by an owner.
_ACTION_NAME_RE: Final = re.compile(r"^[a-z][a-z0-9_]{2,39}$")
_PLACEHOLDER_RE: Final = re.compile(r"\{\{\s*([^{}\s]+)\s*\}\}")
#: Dotted placeholders the engine fills itself; any other dotted one is refused.
_PLATFORM_PLACEHOLDERS: Final = frozenset({"call.id"})
_MIN_DESCRIPTION: Final = 10
_MAX_URL: Final = 2048
_MAX_PARAMS: Final = 20
_MAX_BODY: Final = 8000
_MAX_SPOKEN: Final = 200


def action_problems(definition: ActionDefinition) -> list[str]:
    """Every rule of ours `definition` breaks, as sentences an owner can act on."""
    problems: list[str] = []
    if not _ACTION_NAME_RE.match(definition.name):
        problems.append(
            "its name must be 3 to 40 lower-case letters, numbers or underscores, "
            "starting with a letter"
        )
    if len(definition.description.strip()) < _MIN_DESCRIPTION:
        problems.append("its description must say in a sentence when to use it")
    if not definition.url.startswith("https://") or len(definition.url) > _MAX_URL:
        problems.append("its address must be a secure https:// address")
    if len(definition.parameters) > _MAX_PARAMS:
        problems.append(f"it may take at most {_MAX_PARAMS} values from the conversation")
    names = [p.name for p in definition.parameters]
    if len(set(names)) != len(names):
        problems.append("two of its values have the same name")
    for param in definition.parameters:
        if not _ACTION_NAME_RE.match(param.name):
            problems.append(
                f"the value '{param.name}' needs a name of 3 to 40 lower-case letters, "
                "numbers or underscores, starting with a letter"
            )
        if not param.description.strip():
            problems.append(f"the value '{param.name}' needs a description")
    body = definition.body_template()
    if len(body) > _MAX_BODY:
        problems.append("the values it sends are too long together")
    for placeholder in _PLACEHOLDER_RE.findall(definition.url + body):
        if "." in placeholder:
            if placeholder not in _PLATFORM_PLACEHOLDERS:
                problems.append(f"'{{{{{placeholder}}}}}' is not something the call can fill")
        elif placeholder not in names:
            problems.append(f"'{{{{{placeholder}}}}}' has no value of that name")
    if definition.speak_before and len(definition.speak_before) > _MAX_SPOKEN:
        problems.append(f"what it says while it runs must be at most {_MAX_SPOKEN} characters")
    return problems


def assert_action_acceptable(definition: ActionDefinition) -> None:
    """Refuse, in words, an action the calling system would reject."""
    problems = action_problems(definition)
    if problems:
        raise ProblemError(
            kind="validation",
            code="engine_action_invalid",
            title="An action cannot be added to the calling system",
            detail=f"The action '{definition.name}' cannot be added: " + "; ".join(problems) + ".",
            remediation="Fix the action on the agent's Actions screen, then switch it on again.",
        )


def same_json(held: str | None, wanted: str) -> bool:
    if held is None:
        return False
    try:
        return bool(json.loads(held) == json.loads(wanted))
    except ValueError:
        return False


@dataclass(frozen=True, slots=True)
class VendorAction:
    action_id: str
    name: str
    description: str
    method: str
    url: str
    parameters: tuple[ActionParam, ...]
    body_template: str | None
    header_names: frozenset[str]
    enabled: bool
    speak_before: str | None = None
    #: The value of our header, on an engine that returns it, so a secret that is not the one
    #: we hold is seen rather than assumed.
    secret: str | None = field(default=None, repr=False)

    def matches(self, wanted: ActionDefinition) -> bool:
        """Does the engine hold exactly what we would send, our header included?"""
        return (
            self.description == wanted.description
            and self.method.upper() == "POST"
            and self.url == wanted.url
            and self.parameters == wanted.parameters
            and same_json(self.body_template, wanted.body_template())
            and (self.speak_before or None) == (wanted.speak_before or None)
            and SECRET_HEADER.lower() in {h.lower() for h in self.header_names}
        )


@dataclass(frozen=True, slots=True)
class LiveCall:
    """One call as the engine describes it."""

    engine_call_id: str
    direction: str | None
    #: The customer's number as the engine prints it.
    phone: str | None
    #: Our `reference` on a call we placed: our `calls.id`.
    reference: str | None
    #: The engine agent that is on the call.
    agent_ref: str | None = None
    #: The engine's status word: `ringing` or `connected` while it is live.
    status: str | None = None

    @property
    def live(self) -> bool:
        return self.status in ("ringing", "connected")


@dataclass(frozen=True, slots=True)
class ActionTestResult:
    ok: bool
    status: int


__all__ = [
    "CALL_ID_FIELD",
    "CALL_ID_HEADER",
    "CALL_ID_PLACEHOLDER",
    "SECRET_HEADER",
    "ActionDefinition",
    "ActionParam",
    "ActionTestResult",
    "LiveCall",
    "VendorAction",
    "action_problems",
    "assert_action_acceptable",
    "same_json",
]
