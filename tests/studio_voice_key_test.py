"""Our Cartesia key reaches every workspace that holds it, and every Studio client workspace is
kept on it (D-717).

`ops/secret_routes.set_secret_route` enqueues `push_studio_voice_key` through the outbox for a
`cartesia_api_key` version. It replaces the key held in our developer workspace (its switch
untouched) and fans out one `push_studio_voice_key_to_workspace` per Studio client workspace,
each with its own retries and alarm. The hourly `sweep_studio_workspaces` verifies each Studio
workspace, repairs one found off (Clear agents kept off first), and alarms when our developer
workspace's switch is on, which it never turns off itself.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from apps.api.core.errors import ProblemError
from apps.api.db.session import admin_session, untenanted_session
from apps.api.engine.fake import FakeEngine
from apps.api.main import app
from apps.api.ops import secret_routes
from apps.workers import studio_voice_key
from arq import Retry
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.hosted_voice_fakes import (
    OFF_KEY,
    READY_KEY,
    STUDIO_WS,
    HostingEngine,
    selected,
    use_studio_workspace,
)

HELD = OFF_KEY.model_copy(update={"voice_provider": "cartesia"})


@pytest.fixture
def stored_key(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, str | None]]:
    """The key the store resolves, as a dict a test edits."""
    holder: dict[str, str | None] = {"key": "sk_car_new"}

    async def _key() -> str | None:
        return holder["key"]

    monkeypatch.setattr(studio_voice_key, "_current_key", _key)
    yield holder


@pytest.fixture
def fanned(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """The per-workspace jobs a rotation enqueued, captured instead of written."""
    jobs: list[dict[str, Any]] = []

    async def _enqueue(session: Any, *, job: str, payload: dict[str, Any]) -> uuid.UUID:
        jobs.append({"job": job, **payload})
        return uuid.uuid4()

    monkeypatch.setattr(studio_voice_key, "enqueue_outbox", _enqueue)
    return jobs


@pytest.fixture
def alarms(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    raised: list[tuple[str, str]] = []
    monkeypatch.setattr(
        studio_voice_key,
        "alert",
        lambda stage, code, **kw: raised.append((code, str(kw.get("detail")))),
    )
    return raised


async def test_a_rotation_replaces_the_held_key_and_fans_out_one_push_per_studio_workspace(
    stored_key: dict[str, str | None],
    fanned: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    row = use_studio_workspace(monkeypatch)
    engine = HostingEngine(key_state=HELD)
    with selected(engine):
        result = await studio_voice_key.push_studio_voice_key({}, {"version": 2})
    assert result == "developer=pushed workspaces=1"
    # The model is kept by the platform, so only the key is sent; ours is never switched on.
    assert engine.installed == [("cartesia", None)] and engine.installed_in == [None]
    assert engine.enabled == 0
    assert fanned == [
        {"job": studio_voice_key.PUSH_TO_WORKSPACE_JOB, "tenant_id": str(row.tenant_id)}
    ]


async def test_a_developer_workspace_holding_no_key_still_fans_out(
    stored_key: dict[str, str | None],
    fanned: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_studio_workspace(monkeypatch)
    engine = HostingEngine(key_state=OFF_KEY)
    with selected(engine):
        result = await studio_voice_key.push_studio_voice_key({}, {})
    assert result == "developer=not_held workspaces=1"
    assert engine.installed == [] and len(fanned) == 1


async def test_an_unreadable_developer_workspace_pages_and_still_fans_out(
    stored_key: dict[str, str | None],
    fanned: list[dict[str, Any]],
    alarms: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_studio_workspace(monkeypatch)
    engine = HostingEngine(key_state=HELD)

    async def _unreadable() -> Any:
        raise ProblemError(kind="dependency", code="engine_unavailable", title="x", detail="x")

    monkeypatch.setattr(engine, "own_key_state", _unreadable)
    with selected(engine):
        result = await studio_voice_key.push_studio_voice_key({}, {})
    assert result == "developer=failed workspaces=1"
    assert [code for code, _ in alarms] == ["studio_voice_key_push_failed"]
    assert len(fanned) == 1


async def test_nothing_is_pushed_without_a_key_or_on_an_engine_hosting_no_voices(
    stored_key: dict[str, str | None], fanned: list[dict[str, Any]]
) -> None:
    with selected(FakeEngine()):
        assert await studio_voice_key.push_studio_voice_key({}, {}) == "not_hosted"
    stored_key["key"] = None
    engine = HostingEngine(key_state=HELD)
    with selected(engine):
        assert await studio_voice_key.push_studio_voice_key({}, {}) == "no_key"
    assert engine.installed == [] and fanned == []


async def test_a_workspace_push_installs_the_key_in_that_clients_workspace(
    stored_key: dict[str, str | None], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _ws(tenant_id: Any) -> str:
        return STUDIO_WS

    monkeypatch.setattr(studio_voice_key, "workspace_for_tenant", _ws)
    engine = HostingEngine(key_state=OFF_KEY)
    with selected(engine):
        result = await studio_voice_key.push_studio_voice_key_to_workspace(
            {"job_try": 1}, {"tenant_id": str(uuid.uuid4())}
        )
    assert result == "pushed" and engine.installed_in == [STUDIO_WS]


@pytest.mark.parametrize("attempt", [1, 99])
async def test_a_failed_workspace_push_retries_then_pages_without_the_key(
    stored_key: dict[str, str | None],
    alarms: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    attempt: int,
) -> None:
    async def _ws(tenant_id: Any) -> str:
        return STUDIO_WS

    monkeypatch.setattr(studio_voice_key, "workspace_for_tenant", _ws)
    engine = HostingEngine()

    async def _refused(**kw: Any) -> None:
        raise ProblemError(kind="dependency", code="engine_unavailable", title="x", detail="x")

    engine.install_own_voice_key = _refused  # type: ignore[method-assign]
    payload = {"tenant_id": str(uuid.uuid4())}
    with selected(engine):
        if attempt == 1:
            with pytest.raises(Retry):
                await studio_voice_key.push_studio_voice_key_to_workspace(
                    {"job_try": attempt}, payload
                )
            assert alarms == []
            return
        result = await studio_voice_key.push_studio_voice_key_to_workspace(
            {"job_try": attempt}, payload
        )
    assert result == "failed"
    assert [code for code, _ in alarms] == ["studio_voice_key_push_failed"]
    assert "sk_car_new" not in alarms[0][1]


async def test_the_hourly_check_records_a_ready_workspace_and_repairs_one_found_off(
    alarms: list[tuple[str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.api.core.settings import get_settings

    use_studio_workspace(monkeypatch)
    ready = HostingEngine(key_state=OFF_KEY)
    ready.workspace_keys[STUDIO_WS] = READY_KEY
    with selected(ready):
        assert "ok=1 repaired=0 failed=0" in await studio_voice_key.sweep_studio_workspaces({})
    assert ready.enabled == 0 and alarms == []

    monkeypatch.setenv("CARTESIA_API_KEY", "sk_car_test")
    get_settings.cache_clear()
    try:
        drifted = HostingEngine(key_state=OFF_KEY)
        drifted.workspace_keys[STUDIO_WS] = OFF_KEY
        with selected(drifted):
            summary = await studio_voice_key.sweep_studio_workspaces({})
    finally:
        monkeypatch.delenv("CARTESIA_API_KEY", raising=False)
        get_settings.cache_clear()
    assert "repaired=1" in summary
    assert drifted.installed_in == [STUDIO_WS] and drifted.enabled == 1
    assert drifted.workspace_keys[STUDIO_WS].speaks_on_own_voice
    assert [code for code, _ in alarms] == ["studio_workspace_repaired"]


async def test_a_workspace_that_cannot_be_repaired_pages(
    alarms: list[tuple[str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.api.core.settings import get_settings

    use_studio_workspace(monkeypatch)
    monkeypatch.delenv("CARTESIA_API_KEY", raising=False)
    get_settings.cache_clear()
    engine = HostingEngine(key_state=OFF_KEY)
    engine.workspace_keys[STUDIO_WS] = OFF_KEY
    try:
        with selected(engine):
            summary = await studio_voice_key.sweep_studio_workspaces({})
    finally:
        get_settings.cache_clear()
    assert "failed=1" in summary and engine.enabled == 0
    assert [code for code, _ in alarms] == ["studio_workspace_drift"]


async def test_a_failed_repair_is_recorded_on_the_workspace(
    alarms: list[tuple[str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """FAILS IF: the hourly check's failure record rides the transaction the failure rolls
    back, so the workspace still reads as on (`studio_on_in_workspace`) and the admin page the
    alarm points at shows no error code."""
    from apps.api.core.settings import get_settings
    from apps.api.db.session import tenant_session
    from apps.api.tenancy.engine_workspace import studio_on_in_workspace
    from tests.conftest import create_org_with_receptionist
    from tests.workspace_support import give_own_workspace

    created = await create_org_with_receptionist(
        name="Drift Homes",
        slug=f"drift-{uuid.uuid4().hex[:8]}",
        vertical_template="real_estate",
        billing_email=None,
        created_by=None,
    )
    tenant_id = uuid.UUID(str(created["id"]))
    workspace = await give_own_workspace(tenant_id)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE tenant_engine_workspaces SET studio_enabled_at = now() "
                "WHERE tenant_id = :tid"
            ),
            {"tid": tenant_id},
        )
    monkeypatch.delenv("CARTESIA_API_KEY", raising=False)
    get_settings.cache_clear()
    engine = HostingEngine(key_state=OFF_KEY)
    engine.workspace_keys[workspace] = OFF_KEY
    try:
        with selected(engine):
            outcome = await studio_voice_key.check_studio_workspace(engine, tenant_id, workspace)
    finally:
        get_settings.cache_clear()
    assert outcome == "failed"
    async with tenant_session(tenant_id) as session:
        code = (
            await session.execute(
                text("SELECT studio_error_code FROM tenant_engine_workspaces WHERE tenant_id = :t"),
                {"t": tenant_id},
            )
        ).scalar()
        assert code is not None
        assert not await studio_on_in_workspace(session, tenant_id)


async def test_one_workspace_crashing_does_not_skip_the_rest(
    alarms: list[tuple[str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """FAILS IF: an error that is not a platform refusal in one workspace's check ends the
    hourly sweep, so every Studio workspace after it goes unchecked."""
    from types import SimpleNamespace

    rows = [SimpleNamespace(tenant_id=uuid.uuid4(), workspace_id=f"org_{i}") for i in (1, 2)]

    async def two_workspaces(*, limit: int = 1000) -> list[Any]:
        return rows

    async def check(_engine: Any, _tenant: Any, workspace: str) -> str:
        if workspace == "org_1":
            raise TimeoutError
        return "ok"

    async def developer(_engine: Any) -> str:
        return "ok"

    monkeypatch.setattr(studio_voice_key, "studio_workspaces", two_workspaces)
    monkeypatch.setattr(studio_voice_key, "_check_workspace", check)
    monkeypatch.setattr(studio_voice_key, "check_developer_studio", developer)
    with selected(HostingEngine(key_state=OFF_KEY)):
        summary = await studio_voice_key.sweep_studio_workspaces({})
    assert "ok=1 repaired=0 failed=1" in summary


def _no_client_workspaces(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _none(*, limit: int = 1000) -> list[Any]:
        return []

    monkeypatch.setattr(studio_voice_key, "studio_workspaces", _none)


def _no_routes(monkeypatch: pytest.MonkeyPatch) -> None:
    """The route table is global and other tests leave rows in it."""
    from apps.api.agents import studio_voices

    async def _none(session: Any, *, engine: str) -> list[Any]:
        return []

    monkeypatch.setattr(studio_voices, "published_routes", _none)


async def test_our_developer_workspace_on_is_left_alone(
    alarms: list[tuple[str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """D-727: the developer workspace's switch is expected ON, so ON is quiet."""
    _no_client_workspaces(monkeypatch)
    engine = HostingEngine(key_state=READY_KEY)
    with selected(engine):
        summary = await studio_voice_key.sweep_studio_workspaces({})
    assert summary.startswith("developer=ok")
    assert alarms == [] and engine.enabled == 0


async def test_our_developer_workspace_found_off_is_switched_back_on_and_alarmed(
    alarms: list[tuple[str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_client_workspaces(monkeypatch)
    _no_routes(monkeypatch)
    engine = HostingEngine(key_state=OFF_KEY.model_copy(update={"voice_provider": "cartesia"}))
    with selected(engine):
        summary = await studio_voice_key.sweep_studio_workspaces({})
    assert summary.startswith("developer=repaired")
    assert [code for code, _ in alarms] == ["studio_developer_repaired"]
    assert engine.enabled_in == [None] and engine.key_state.speaks_on_own_voice


async def test_a_developer_workspace_that_cannot_be_switched_back_on_is_alarmed(
    alarms: list[tuple[str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.api.agents import studio_voices

    _no_client_workspaces(monkeypatch)

    async def _refused(session: Any, engine: Any, *, model: str | None = None) -> Any:
        raise ProblemError(
            kind="conflict", code="studio_agents_not_kept_off", title="t", detail="d"
        )

    monkeypatch.setattr(studio_voices, "ensure_developer_studio", _refused)
    engine = HostingEngine(key_state=OFF_KEY.model_copy(update={"voice_provider": "cartesia"}))
    with selected(engine):
        summary = await studio_voice_key.sweep_studio_workspaces({})
    assert summary.startswith("developer=failed")
    assert [code for code, _ in alarms] == ["studio_developer_drift"]


async def test_a_deployment_that_never_set_studio_up_is_not_drift(
    alarms: list[tuple[str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    _no_client_workspaces(monkeypatch)
    engine = HostingEngine(key_state=OFF_KEY)
    with selected(engine):
        summary = await studio_voice_key.sweep_studio_workspaces({})
    assert summary.startswith("developer=not_set_up")
    assert alarms == [] and engine.enabled == 0


async def test_the_key_is_read_from_the_store_and_falls_back_to_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from apps.api.core.settings import get_settings
    from apps.api.ops.secret_service import ResolvedSecrets

    async def _resolved(session: Any) -> ResolvedSecrets:
        return ResolvedSecrets(values={}, unreadable=())

    monkeypatch.setattr(studio_voice_key, "resolve_secrets", _resolved)
    monkeypatch.setenv("CARTESIA_API_KEY", "sk_env")
    get_settings.cache_clear()
    try:
        assert await studio_voice_key._current_key() == "sk_env"
    finally:
        get_settings.cache_clear()


@pytest.mark.parametrize(
    ("key", "job", "dedupe"),
    [
        (
            secret_routes.STUDIO_VOICE_SECRET,
            secret_routes.PUSH_STUDIO_VOICE_KEY_JOB,
            "studio-voice-key",
        ),
        (secret_routes.OWN_MODEL_SECRET, secret_routes.PUSH_OWN_MODEL_KEY_JOB, "own-model-key"),
        (
            secret_routes.COMPARISON_VOICE_SECRET,
            secret_routes.PUSH_COMPARISON_VOICE_KEY_JOB,
            "comparison-voice-key",
        ),
        # Bolna's account holds our keys too (D-1097).
        ("gemini_api_key", secret_routes.PUSH_BOLNA_KEYS_JOB, "bolna-keys:gemini_api_key"),
        ("cartesia_api_key", secret_routes.PUSH_BOLNA_KEYS_JOB, "bolna-keys:cartesia_api_key"),
    ],
)
async def test_saving_a_key_the_voice_platform_holds_enqueues_one_push_per_version(
    monkeypatch: pytest.MonkeyPatch, key: str, job: str, dedupe: str
) -> None:
    """Our Cartesia key (D-717) and our Google key (D-764) are each copied into the voice
    platform, so a new version of either reaches it through the outbox, once per version."""
    from apps.api.ops import secret_routes as routes_module

    admin_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                "VALUES (:id, 'Ops', 'superadmin', now(), now())"
            ),
            {"id": admin_id},
        )
    from apps.api.ops.secret_service import SecretRecord

    version = 900_000 + uuid.uuid4().int % 99_999

    async def _stored(session: Any, *, key: str, value: str, actor_id: Any) -> SecretRecord:
        # Not the real store: a stored key would reach every later test's settings.
        return SecretRecord(
            key=key,
            env_var=key.upper(),
            version=version,
            last_four="abcd",
            kek_id=1,
            created_at="2026-10-08T00:00:00Z",
            created_by=None,
            shadowed_by_env=False,
            versions=version,
            applies="live",
            caveat=None,
            installed=True,
        )

    async def _quiet() -> int:
        return 0

    monkeypatch.setattr(routes_module, "set_secret", _stored)
    monkeypatch.setattr(routes_module, "propagate", _quiet)
    monkeypatch.setattr(routes_module, "alert", lambda *a, **k: None)
    headers = {
        "Authorization": f"Bearer dev:admin:{admin_id}",
        "X-Confirm-Action": f"set_secret:{key}",
    }
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as http:
        response = await http.put(
            f"/v1/ops/secrets/{key}",
            headers=headers,
            json={"value": f"test_{uuid.uuid4().hex}", "reason": "rotation test"},
        )
    assert response.status_code == 200, response.text
    async with admin_session() as session:
        jobs = (
            await session.execute(
                text(
                    "DELETE FROM outbox_messages WHERE dedupe_key LIKE :k RETURNING dedupe_key, job"
                ),
                {"k": f"%:{version}"},
            )
        ).all()
    assert (f"{dedupe}:{version}", job) in [(row[0], row[1]) for row in jobs]
