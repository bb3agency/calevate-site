"""Engine adapters — the ONLY package allowed to see vendor payload shapes.

Hard rule 2 in one sentence: everything else consumes the normalized models in
`calevate_shared` and reaches an engine through `get_engine()`, so swapping vendors
is a change in this directory and nowhere else. The import-linter contract in
`pyproject.toml` enforces it in CI; this docstring only explains why.

Selection is per-environment config (`ENGINE=`, validated against
`calevate_shared.config.EngineName`), never a code branch in a business module. The
permitted names are not respelled here — D-103 removed the second copy of that set and
`tests/engine_name_drift_test.py` fails on a third.

WHAT AN ENGINE CAN DO is a second question, and it is answered here too (D-93). Every
adapter declares an `EngineCapabilities` descriptor, and `engine_capabilities()` is THE
selector business code asks — because implementing the same Protocol never meant giving
the same ANSWERS. `capabilities.py` holds the selector, the one refusal, and the argument
for both; this module re-exports them so a caller needs exactly one import to reach an
engine and to ask what it can do.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable, Container
from contextlib import AbstractContextManager, nullcontext
from functools import wraps
from typing import Any, Final, cast, get_args

from calevate_shared.carrier import RETIRED_NUMBER_PROVIDERS, engine_holding
from calevate_shared.config import SELECTABLE_ENGINES, EngineName, Settings, engine_is_closed
from calevate_shared.engine import EngineCapabilities, VoiceEngine
from calevate_shared.engine_scope import engine_of_handle

from apps.api.core.errors import ProblemError
from apps.api.core.settings import engine_not_chosen, env_var_for, get_settings
from apps.api.engine.acting import acting_engine_name, named_acting_engine, on_engine
from apps.api.engine.capabilities import (
    EngineCapabilityAbsentError,
    engine_capabilities,
    engine_lacks,
    engine_not_configured,
    require_capability,
    require_speech_leg,
)

_instances: dict[str, VoiceEngine] = {}
#: The console-managed credential each cached adapter was built with. An adapter copies its key
#: when it is built, so one whose key an operator has since replaced is built again.
_built_with: dict[str, str | None] = {}


def _console_credential(cfg: Settings) -> str | None:
    return cfg.bolna_api_key if cfg.engine == "bolna" else None


def build_engine(cfg: Settings) -> VoiceEngine:
    """THE branch, and the only one: engine name → adapter, built from THESE settings.

    Split out of `get_engine` (D-104) so a caller that must not see a cached answer has
    somewhere honest to go. `get_engine` keys its cache on the engine NAME alone, which is
    right for the request path — one process serves one deployment, and an adapter that
    copies a credential at construction keeps it for the life of the process. It is WRONG
    for a caller that hands in a `Settings` it built itself: it would get back an adapter
    constructed from a different
    one and never know. `runtime_config_missing_keys` is exactly that caller, and readiness
    answering about the wrong configuration is worse than readiness not answering.

    The `EngineName` annotation is load-bearing: mypy's `warn_unreachable` proves the
    `else` is reachable only by `fake`, so a name added to `EngineName` without a branch
    here is a type error rather than a silently-fake engine.
    """
    name: EngineName = cfg.engine
    if name == "bolna":
        from apps.api.engine.bolna import BolnaEngine

        return BolnaEngine(api_key=cfg.bolna_api_key)
    if name == "pipecat":
        from apps.api.engine.pipecat import PipecatEngine

        return PipecatEngine()
    if engine_not_chosen(cfg):
        # Nobody chose it: no engine is saved, or the saved one is unknown to this release or could
        # not be read, and `.env` names none. The test double would report calls nobody received.
        # A client can read this one; what to do is the alarm's and readiness's to say.
        raise ProblemError(
            kind="dependency",
            code="engine_not_chosen",
            title="Calls are stopped",
            detail="Calls are stopped while we put right a setting on our side.",
            remediation="Try again in a few minutes. We have been told.",
        )
    from apps.api.engine.fake import FakeEngine

    return FakeEngine()


def get_engine(settings: Settings | None = None) -> VoiceEngine:
    """The engine this code acts on: the selected one for NEW work (every publish, purchase
    and listing), or the one an enclosing `on_engine` block named.

    An existing call, published agent or knowledge handle is reached through `engine_for`, or
    inside a block that names its engine (`acting_for`): an operator may have switched engines
    since it was made (D-1097).
    One adapter instance per engine name per process (httpx clients are reused), until its
    key is replaced in the console."""
    if settings is None and (acting := named_acting_engine()) is not None:
        return engine_named(acting)
    cfg = settings or get_settings()
    name = cfg.engine
    credential = _console_credential(cfg)
    if name not in _instances or _built_with.get(name, credential) != credential:
        _instances[name] = build_engine(cfg)
        _built_with[name] = credential
    return _instances[name]


def engine_named(name: EngineName) -> VoiceEngine:
    """The adapter of one engine, whichever is selected: what a job that carries its engine's
    name runs on, so a switch never reads one vendor's call from another."""
    cfg = get_settings()
    return get_engine(cfg if cfg.engine == name else cfg.model_copy(update={"engine": name}))


def engine_for(handle: str) -> VoiceEngine | None:
    """The engine that issued `handle`: an agent, call, number or knowledge handle we hold.

    None for a handle of the retired ThinnestAI (`engine_scope.is_retired_handle`): no adapter
    can reach it, so the caller skips whatever it would have asked the vendor and leaves or
    closes the record in our own, as for an engine on `closed_engines`."""
    issuer = engine_of_handle(handle, selected=get_settings().engine)
    return None if issuer is None else engine_named(issuer)


def acting_for(handle: str) -> AbstractContextManager[None]:
    """A block that acts on the engine that issued `handle`. A retired ThinnestAI handle names
    no engine, so the block acts on the selected one, which must never be handed that handle:
    a caller that may hold one asks `engine_for` first and skips on None."""
    issuer = engine_of_handle(handle, selected=get_settings().engine)
    return nullcontext() if issuer is None else on_engine(issuer)


def acting_on(name: str) -> AbstractContextManager[None]:
    """A block that acts on the engine a job or row names. A name this build lacks acts on
    the selected engine: an old row's, whose handle nothing here can reach anyway."""
    if name not in SELECTABLE_ENGINES:
        return nullcontext()
    return on_engine(cast("EngineName", name))


def known_engine(name: str) -> VoiceEngine | None:
    """`engine_named` for a name read from a job or a row; None for one this build lacks."""
    return engine_named(cast("EngineName", name)) if name in SELECTABLE_ENGINES else None


def in_reach(name: EngineName) -> bool:
    """Can anything of ours still ask this engine: the selected one, or another we hold a key to
    and nobody has said is gone?"""
    cfg = get_settings()
    return name == cfg.engine or (
        not engine_is_closed(cfg, name) and engine_named(name).holds_credentials()
    )


def engines_holding_credentials() -> list[VoiceEngine]:
    """The selected engine first, then every other real engine this deployment can reach: the
    ones whose calls may still be running or still settling. Never `fake` unless selected."""
    cfg = get_settings()
    others = (name for name in get_args(EngineName) if name not in (cfg.engine, "fake"))
    return [get_engine(cfg), *(engine_named(name) for name in others if in_reach(name))]


def number_holder_in_reach(provider: str | None) -> bool:
    """Can we still act on a number recorded under `provider`? False only when an engine's
    account holds it and we hold no key to that engine any more: it can then be neither given
    back nor answered, and nobody is charged for it. A number of the retired platform is never
    in reach, whichever engine is selected. The fake stands in for every engine."""
    if provider in RETIRED_NUMBER_PROVIDERS:
        return False
    holder = engine_holding(provider)
    if holder is None or get_settings().engine in (holder, "fake"):
        return True
    return reachable_among({holder}) is not None


def reachable_among(names: Container[str]) -> EngineName | None:
    """The engine of `names` this deployment can still reach: the selected one first. For work
    that only one kind of engine has and that outlives a switch away from it: closing a client's
    workspace there, erasing what it holds, its own do-not-call list."""
    return next(
        (cast("EngineName", e.name) for e in engines_holding_credentials() if e.name in names),
        None,
    )


#: A sweep's later engines are left for its next tick once this much of it has gone, so two
#: engines never take one job past `WORKER_JOB_TIMEOUT_S`. The order alternates every ten
#: minutes, so a slow engine cannot keep the other from ever being reached.
_SWEEP_SHARE_S: Final = 120.0
_SWEEP_TURN_S: Final = 600


async def on_every_engine(sweep: Callable[[], Awaitable[str]]) -> str:
    """Run `sweep` once acting on each engine in `engines_holding_credentials`, so calls and
    agents on an engine being left are still looked after.

    One engine's failure does not stop the others; the first is raised once all have run, so
    the job still fails and retries. The summary names the engines only when there is more
    than one, which is when a reader needs to know whose numbers they are."""
    engines = engines_holding_credentials()
    if len(engines) == 1:
        return await sweep()
    turn = int(time.time()) // _SWEEP_TURN_S % len(engines)
    began = time.monotonic()
    parts: list[str] = []
    failed: Exception | None = None
    for engine in (*engines[turn:], *engines[:turn]):
        if parts and time.monotonic() - began > _SWEEP_SHARE_S:
            parts.append(f"{engine.name}: next tick")
            continue
        try:
            with acting_on(engine.name):
                parts.append(f"{engine.name}: {await sweep()}")
        except Exception as exc:
            failed = failed or exc
            parts.append(f"{engine.name}: {type(exc).__name__}")
    if failed is not None:
        raise failed
    return "; ".join(parts)


type _Sweep = Callable[[dict[str, Any]], Awaitable[str]]
type _Job = Callable[[dict[str, Any], dict[str, Any]], Awaitable[str]]


def sweeps_every_engine(sweep: _Sweep) -> _Sweep:
    """A cron job whose one tick covers every engine in reach (`on_every_engine`)."""

    @wraps(sweep)
    async def every(ctx: dict[str, Any]) -> str:
        return await on_every_engine(lambda: sweep(ctx))

    return every


def on_the_jobs_engine(job: _Job) -> _Job:
    """A job about something an engine told us or holds, acting on that engine whichever is
    selected when it runs: the one its payload names, else the one that issued the call it
    names.

    A job naming an engine this build lacks, or a call of the retired ThinnestAI, is skipped:
    nothing can be asked about it, and running it on the selected engine would ask that one
    about a call it never had."""

    @wraps(job)
    async def named(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
        engine, call = payload.get("engine"), payload.get("execution_id")
        scope: AbstractContextManager[None]
        if isinstance(engine, str) and engine:
            if engine not in SELECTABLE_ENGINES:
                return f"skipped: {engine} is no engine of this build"
            scope = on_engine(cast("EngineName", engine))
        elif isinstance(call, str) and call:
            if engine_for(call) is None:
                return "skipped: the call is on a retired engine"
            scope = acting_for(call)
        else:
            scope = nullcontext()
        with scope:
            return await job(ctx, payload)

    return named


def missing_engine_credential_keys(cfg: Settings) -> tuple[str, ...]:
    """The environment keys the SELECTED engine needs and does not have.

    WHY THE ADAPTER ANSWERS (D-104). The alternative is one `if cfg.engine == ...` per
    vendor in `core/settings.py`, which is how `/healthz/ready` once reported a
    credential-less deployment fit to take traffic: every new engine needs another branch,
    and whoever adds it is editing a core module to record a fact about a vendor, which
    hard rule 2 says only `apps/api/engine/` may hold.

    So the adapter answers both halves: `holds_credentials()` for whether it can reach its
    vendor (this is the one authority; the second, uncalled one is gone — P2.6), and
    `credential_env_keys` for what to NAME in the readiness response. Readiness needs the
    name, not just the verdict, because "not ready" without the key an operator must set
    is a red light with no next step.

    Built uncached from `cfg`, never `get_engine` — see `build_engine`.
    """
    if engine_not_chosen(cfg):
        return (env_var_for("engine"),)
    adapter = build_engine(cfg)
    return () if adapter.holds_credentials() else adapter.credential_env_keys


def all_credential_env_keys() -> tuple[str, ...]:
    """Every environment variable ANY engine adapter reads a credential from.

    DERIVED from `EngineName` and the adapters, never retyped — a fourth engine is
    covered by the function that already exists rather than by an edit somebody has to
    remember. `credential_env_keys` is a class-level attribute with a default on every
    adapter, so this needs no `Settings` and no constructed engine, which is what lets
    `tests/conftest.py` call it before any configuration exists.

    Its one caller is the test harness. `_no_ambient_credentials` strips these for the
    same reason it strips `AWS_*`: a developer whose `.env` carries a real vendor key was
    silently running a DIFFERENT suite from CI, and the two readiness tests that assert a
    key is ABSENT failed on their machine and nowhere else — the exact class
    `tests/harness_ambient_env_test.py` was written to end, arriving through a door that
    file did not cover.
    """
    from apps.api.engine.bolna import BolnaEngine
    from apps.api.engine.fake import FakeEngine
    from apps.api.engine.pipecat import PipecatEngine

    # KEYED OFF EACH ADAPTER'S OWN `name`, and NEVER a literal set of engine names here:
    # `tests/engine_name_drift_test.py` fails a third spelling, because this repo has
    # exactly two homes for that set — `EngineName`/`SELECTABLE_ENGINES` (which names
    # `ENGINE=` may take) and `WEBHOOK_AUTH_BY_ENGINE` (which names have an authenticity
    # story) — and a third spelling drifts the first time either grows. The adapters
    # already declare `name`, so the mapping is derivable and the literal bought nothing.
    adapters: tuple[type[VoiceEngine], ...] = (
        FakeEngine,
        BolnaEngine,
        PipecatEngine,
    )
    by_name = {adapter.name: adapter for adapter in adapters}
    # Exhaustiveness against the Literal rather than against the tuple above: an engine
    # added to `EngineName` without an adapter here is a failure, not a credential that
    # silently stops being stripped.
    missing = set(get_args(EngineName)) - set(by_name)
    if missing:
        raise AssertionError(
            f"engines with no adapter in all_credential_env_keys: {sorted(missing)}"
        )
    keys: list[str] = []
    for adapter in by_name.values():
        for key in adapter.credential_env_keys:
            if key not in keys:
                keys.append(key)
    return tuple(keys)


def reset_engine_cache() -> None:
    """Tests switch engines between cases; production never calls this."""
    _instances.clear()
    _built_with.clear()


__all__ = [
    "EngineCapabilities",
    "EngineCapabilityAbsentError",
    "acting_engine_name",
    "acting_for",
    "acting_on",
    "all_credential_env_keys",
    "build_engine",
    "engine_capabilities",
    "engine_for",
    "engine_lacks",
    "engine_named",
    "engine_not_configured",
    "engines_holding_credentials",
    "get_engine",
    "in_reach",
    "known_engine",
    "missing_engine_credential_keys",
    "number_holder_in_reach",
    "on_engine",
    "on_every_engine",
    "on_the_jobs_engine",
    "reachable_among",
    "require_capability",
    "require_speech_leg",
    "reset_engine_cache",
    "sweeps_every_engine",
]
