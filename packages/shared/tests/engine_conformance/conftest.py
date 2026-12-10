"""Conformance fixtures: every adapter runs the SAME suite.

The suite lives in `packages/shared` on purpose — it tests the CONTRACT, not an
implementation, so it belongs next to the Protocol rather than inside `apps/api`.
Bolna is exercised against a double of its documented REST surface and our own loop against
its records (`tests/engine_subjects/`); the fake engine runs as itself. None touches the network —
`make conformance` must be runnable on a plane.

Adding an engine = adding one entry to `ENGINE_IDS` and a factory below. If the new
adapter cannot pass unchanged, the contract is wrong or the adapter is leaking.
"""

from __future__ import annotations

from collections.abc import Callable

import httpx
import pytest
from apps.api.engine.fake import (
    DICTATED_SPEECH_CAPABILITIES,
    EXTERNAL_DEPLOYMENT_CAPABILITIES,
    FakeEngine,
)
from calevate_shared.engine import VoiceEngine
from tests.engine_subjects.bolna import BOLNA
from tests.engine_subjects.pipecat import PIPECAT, PipecatSubject
from tests.engine_subjects.subject import Subject

#: The engines on our own keys (D-1097), each over a double of its vendor in a module of its
#: own under `tests/engine_subjects/`. Adding one is its import and its name here.
OWN_KEY_SUBJECTS: dict[str, Subject] = {subject.engine_id: subject for subject in (BOLNA, PIPECAT)}

#: THE SUBJECTS.
#:
#: `OWN_KEY_SUBJECTS` are the production adapters, each over a double of its vendor.
#:
#: `fake-restricted` is the `FakeEngine` class running an engine-dictates-speech descriptor
#: with a signed-webhook verifier, so the speech-control refusals and the `hmac` branch stay
#: executable with no transport stub to maintain.
#:
#: `fake-deployed` is the only subject that satisfies the ALTERNATIVE half of hard rule 5
#: (D-280/D-282): an engine whose agents are deployed elsewhere, whose
#: `create_agent`/`get_agent` refuse by name, and which carries our prompt onto every call
#: through `CallContext.system_prompt`. Without it the branch where an externally-deployed
#: engine actually dials would be contract nothing executes.
ENGINE_IDS = [
    "fake",
    "fake-restricted",
    "fake-deployed",
    *OWN_KEY_SUBJECTS,
]


# How many calls the FAKE engine is seeded with to saturate its listing. It is also that
# engine's configured page size, so one more call than this is a truncated window.
FULL_LISTING_PAGE = 10


#: A stub of ONE vendor route, written by the clause that needs it rather than by this
#: file. The stubs above model a vendor BEHAVING; these model one misbehaving.
VendorHandler = Callable[[httpx.Request], httpx.Response]

#: How to point ONE HTTP-speaking adapter at a transport of the clause's choosing.
#:
#: Everything else in this file hands out adapters wired to a WELL-BEHAVED stub. The failure
#: paths an adapter meets in production — a throttle, a gateway error, a socket that never
#: answers, a 200 carrying a WAF challenge — are what these recipes let a clause write
#: (D-240).
#:
#: A RECIPE PER ADAPTER rather than one generic builder, because the credential, the base
#: URL and the version pin are exactly the per-vendor half `engine/vendor_http.py`
#: deliberately does not hold. Each call builds a FRESH adapter, so a transport wired to
#: answer 429 forever cannot leak into the next clause's subject.
TRANSPORT_RECIPES: dict[str, Callable[[VendorHandler], VoiceEngine]] = {
    **{
        engine_id: subject.over
        for engine_id, subject in OWN_KEY_SUBJECTS.items()
        if subject.over is not None
    },
}


@pytest.fixture(params=sorted(TRANSPORT_RECIPES))
def ladder(request: pytest.FixtureRequest) -> Callable[[VendorHandler], VoiceEngine]:
    """One HTTP-speaking adapter, over whatever transport the clause hands it."""
    return TRANSPORT_RECIPES[str(request.param)]


@pytest.fixture
def transport_recipe_ids() -> frozenset[str]:
    """Which adapters the transport-ladder clauses actually ran against."""
    return frozenset(TRANSPORT_RECIPES)


@pytest.fixture
def http_speaking_engine_ids() -> frozenset[str]:
    """Which adapters in the roster reach their vendor over HTTP.

    Every real adapter does, by definition. `FakeEngine` is the one subject that does not,
    because it IS the vendor — so it is identified by its TYPE rather than by its name,
    and a third vendor added to `ENGINE_IDS` lands in this set automatically. That is what
    makes the roster clause in `contract_test.py` bite rather than pass vacuously.
    """
    return frozenset(
        eid for eid in ENGINE_IDS if not isinstance(make_engine(eid), _IN_PROCESS_ADAPTERS)
    )


#: THE ADAPTERS THAT REACH NO VENDOR OVER HTTP, so the transport ladder has nothing to
#: measure on them. `FakeEngine` IS the vendor, and our own loop's records are our tables. A
#: tuple rather than a name check, so
#: `test_every_adapter_that_speaks_http_is_held_to_the_transport_clauses` still refuses an
#: HTTP-speaking adapter that simply forgot to add a recipe.
_IN_PROCESS_ADAPTERS: tuple[type, ...] = (FakeEngine, PipecatSubject)


def make_engine(engine_id: str, *, listing_rows: int = 1) -> VoiceEngine:
    if engine_id == "fake":
        return FakeEngine(listing_page_size=FULL_LISTING_PAGE)
    if engine_id == "fake-restricted":
        return FakeEngine(
            listing_page_size=FULL_LISTING_PAGE,
            capabilities=DICTATED_SPEECH_CAPABILITIES,
            # Its own name, not "fake": `WEBHOOK_AUTH_BY_ENGINE` is keyed by name and
            # this instance authenticates differently, so sharing a name would make that
            # table ambiguous — and the table is what the voice-runtime receiver reads.
            name="fake-restricted",
        )
    if engine_id == "fake-deployed":
        return FakeEngine(
            listing_page_size=FULL_LISTING_PAGE,
            capabilities=EXTERNAL_DEPLOYMENT_CAPABILITIES,
            # Its own name for `fake-restricted`'s reason: `WEBHOOK_AUTH_BY_ENGINE` is
            # keyed by name, and two instances answering to one name while declaring
            # different capabilities make that table ambiguous.
            name="fake-deployed",
        )
    if engine_id in OWN_KEY_SUBJECTS:
        return OWN_KEY_SUBJECTS[engine_id].make(listing_rows > 1)
    raise AssertionError(f"no engine in the roster is called {engine_id!r}")


@pytest.fixture(params=ENGINE_IDS)
def engine(request: pytest.FixtureRequest) -> VoiceEngine:
    return make_engine(request.param)


def saturated(engine: VoiceEngine) -> VoiceEngine:
    """Drive an adapter's `list_executions` to a FULL page — the truncation case.

    Every adapter reaches it differently and none of them may EXPOSE how (hard rule 2):
    each vendor's double answers with exactly a page's worth of rows, and the fake engine is
    given more calls than its page size. What the contract test asserts
    afterwards is identical for all of them — the caller is TOLD the answer may be short.

    A function rather than only a fixture because the adapter audit
    (`tests/engine_audit_test.py`) runs these clauses against saboteur adapters outside
    pytest's fixture machinery, and a clause it cannot set up is a clause no saboteur can
    ever fail.
    """
    if isinstance(engine, FakeEngine):
        # A FRESH instance of the same adapter class, never the one passed in: seeding
        # eleven calls into a shared engine would change what every other clause sees,
        # and a suite whose clauses interfere is one that fails in definition order.
        #
        # It carries the ORIGINAL's capabilities and name. Rebuilding with the defaults
        # would silently hand the truncation clause a fully-capable engine while the
        # parameter id still said `fake-restricted` — a saboteur could then hide in the
        # one clause whose subject is constructed rather than passed in.
        saturated_fake = type(engine)(
            listing_page_size=FULL_LISTING_PAGE,
            capabilities=engine.capabilities,
            name=engine.name,
        )
        for i in range(FULL_LISTING_PAGE + 1):
            saturated_fake.seed_inbound_call(
                call_id=f"exec_seed_{i}",
                agent_ref="fakeagent_seed",
                from_e164="+915000000001",
                to_e164="+911140000000",
            )
        return saturated_fake
    assert engine.name in OWN_KEY_SUBJECTS, f"no saturation recipe for {type(engine).__name__}"
    return OWN_KEY_SUBJECTS[engine.name].make(True)


@pytest.fixture(params=ENGINE_IDS)
def saturated_engine(request: pytest.FixtureRequest) -> VoiceEngine:
    return saturated(make_engine(str(request.param)))


@pytest.fixture
def declared_agent_hostings() -> frozenset[str]:
    """Every `agent_hosting` value the roster actually declares.

    Built here rather than in the clause because `ENGINE_IDS` and `make_engine` live here:
    the clause asks which shapes are exercised, and this answers it from the same roster
    every other fixture is parametrised over, so the two cannot describe different suites.
    """
    return frozenset(make_engine(eid).capabilities.agent_hosting for eid in ENGINE_IDS)


@pytest.fixture
def engine_id(request: pytest.FixtureRequest) -> str:
    return str(request.node.callspec.params["engine"])
