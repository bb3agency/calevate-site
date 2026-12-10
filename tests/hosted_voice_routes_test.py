"""The admin Voices panel and the catalogue sync on an engine that hosts its voices (D-687).

Admin-only (`ops:manage`), audited; marking a person's clone is step-up confirmed. The sync
reads the engine's Clear voices and, while our Cartesia key is installed, our own-key voices —
never `list_voices` — and an engine that runs our voices reads no hosted list on a refresh.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

import pytest
from apps.api.agents import hosted_voices
from apps.api.agents.hosted_voices import (
    language_note,
    parse_hosted_voice_id,
    read_hosted_voice,
    rung_of_source,
    rungs_awaiting_setup,
)
from apps.api.agents.languages import BUILT_LANGUAGES
from apps.api.agents.models import PlatformVoiceCatalogEntry
from apps.api.agents.voice_sync import sync_voice_catalogue
from apps.api.billing.payment_routes import voice_tier_not_offered
from apps.api.core.errors import ProblemError
from apps.api.db.session import admin_session, tenant_session, untenanted_session
from apps.api.engine.catalogue import HostedVoice
from apps.api.engine.fake import FakeEngine
from apps.api.engine.own_stack import CLEAR_PROVIDER
from apps.api.main import app
from apps.api.ops import hosted_voice_routes as routes
from apps.workers import storage
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from tests.conftest import create_org_with_receptionist
from tests.hosted_voice_fakes import (
    MP3,
    OFF_KEY,
    WAV,
    CatalogueRows,
    HostingEngine,
    selected,
)

#: The engine `HostingEngine` answers as; the sync files withdrawals under it.
ENGINE = "bolna"


def _clear_id() -> str:
    """A vendor id of a Sarvam Clear voice, the only platform voice we sell."""
    return f"sarvam-v3-{uuid.uuid4().hex[:8]}"


def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://api")


async def _admin() -> tuple[str, UUID]:
    admin_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                "VALUES (:id, 'Ops', 'superadmin', now(), now())"
            ),
            {"id": admin_id},
        )
    return f"dev:admin:{admin_id}", admin_id


@pytest.fixture
async def admin() -> AsyncIterator[dict[str, str]]:
    token, _ = await _admin()
    yield {"Authorization": f"Bearer {token}"}


@pytest.fixture
def previews(monkeypatch: pytest.MonkeyPatch) -> dict[str, bytes]:
    """The object store, in memory: what was stored, and what a vendor link serves."""
    stored: dict[str, bytes] = {}

    async def _store(*, key: str, data: bytes, content_type: str) -> str:
        stored[key] = data
        return key

    async def _fetch(url: str) -> bytes:
        if "broken" in url:
            raise storage.RecordingUnavailableError("preview_unusable")
        return MP3

    monkeypatch.setattr(storage, "store_voice_preview", _store)
    monkeypatch.setattr(storage, "fetch_voice_preview", _fetch)
    return stored


async def _audits(action: str) -> int:
    async with untenanted_session() as session:
        return int(
            (
                await session.execute(
                    text("SELECT count(*) FROM audit_log WHERE action = :a"), {"a": action}
                )
            ).scalar_one()
        )


async def _entry(voice_id: str) -> PlatformVoiceCatalogEntry:
    async with admin_session() as session:
        return (
            await session.execute(
                select(PlatformVoiceCatalogEntry).where(
                    PlatformVoiceCatalogEntry.voice_id == voice_id
                )
            )
        ).scalar_one()


# --- the sync ------------------------------------------------------------------------


async def test_a_refresh_reads_the_hosted_lists_and_never_list_voices(
    hosted_rows: CatalogueRows,
) -> None:
    vendor_id = _clear_id()
    hosted_rows.track(f"engine:{vendor_id}")
    engine = HostingEngine(
        hosted=[HostedVoice(voice_id=vendor_id, label="Priya", source="engine", language="hi")],
        key_state=OFF_KEY,
    )

    async def _never() -> Any:
        raise AssertionError("list_voices must not be called on an engine that hosts voices")

    engine.list_voices = _never  # type: ignore[method-assign]
    async with admin_session() as session:
        result = await sync_voice_catalogue(session, engine)
    assert result.written == 1 and result.complete
    assert result.note == hosted_voices.STUDIO_KEY_OFF_REASON
    assert engine.own_keys_listed == 0
    entry = await _entry(f"engine:{vendor_id}")
    assert (
        entry.provider,
        entry.tts_model,
        entry.origin,
        entry.curation_state,
        entry.vendor_band,
    ) == (CLEAR_PROVIDER, "engine", "synced", "disabled", None)
    assert entry.languages == list(BUILT_LANGUAGES)


async def test_our_voice_key_on_adds_its_voices_and_prunes_what_left(
    hosted_rows: CatalogueRows,
) -> None:
    gone = await hosted_rows.add("byok", label="Old", origin="synced", state="disabled")
    kept = f"k{uuid.uuid4().hex[:8]}"
    hosted_rows.track(f"byok:{kept}")
    engine = HostingEngine(
        own_key=[HostedVoice(voice_id=kept, label="Meera", source="byok", language="te")]
    )
    async with admin_session() as session:
        result = await sync_voice_catalogue(session, engine)
    assert engine.own_keys_listed == 1
    assert result.note is None and result.pruned >= 1
    dropped = await _entry(gone)
    assert (list(dropped.withdrawn_from), dropped.withdrawn_at) == ([ENGINE], None)
    fresh = await _entry(f"byok:{kept}")
    assert (fresh.provider, fresh.languages, fresh.withdrawn_at) == ("cartesia", ["te-IN"], None)


async def test_a_short_own_key_listing_refreshes_what_it_names_and_withdraws_nothing(
    hosted_rows: CatalogueRows, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A listing marked `complete: false` (the voice provider was slow) leaves out voices that
    still exist, so none is withdrawn, and the sync alarms instead."""
    alerts: list[str] = []
    monkeypatch.setattr(hosted_voices, "alert", lambda stage, code, **kw: alerts.append(code))
    absent = await hosted_rows.add("byok", label="Chosen by a client", origin="operator")
    named = f"k{uuid.uuid4().hex[:8]}"
    hosted_rows.track(f"byok:{named}")
    engine = HostingEngine(
        own_key=[HostedVoice(voice_id=named, label="Meera", source="byok", language="te")],
        own_key_complete=False,
    )
    async with admin_session() as session:
        result = await sync_voice_catalogue(session, engine)
    assert (await _entry(absent)).withdrawn_at is None
    assert (await _entry(f"byok:{named}")).withdrawn_at is None
    assert result.pruned == 0
    assert hosted_voices.PARTIAL_LISTING_CODE in alerts


async def test_our_key_not_installed_keeps_the_studio_voices_last_listed(
    hosted_rows: CatalogueRows,
) -> None:
    """Not being able to read the list is not the list being empty: the rows stay, and the
    own-key list is never asked for."""
    voice = await hosted_rows.add("byok")
    engine = HostingEngine(key_state=OFF_KEY)
    async with admin_session() as session:
        result = await sync_voice_catalogue(session, engine)
        assert await hosted_voices.studio_voices_listed(session)
    assert result.note == hosted_voices.STUDIO_KEY_OFF_REASON
    assert engine.own_keys_listed == 0
    assert (await _entry(voice)).withdrawn_at is None


async def test_an_own_key_of_another_provider_is_not_synced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    alerts: list[str] = []
    monkeypatch.setattr(hosted_voices, "alert", lambda stage, code, **kw: alerts.append(code))
    engine = HostingEngine(
        own_key=[HostedVoice(voice_id="x", label="X", source="byok")],
        own_key_provider="elevenlabs",
    )
    async with admin_session() as session:
        result = await sync_voice_catalogue(session, engine)
    assert "studio_voice_key_wrong_provider" in alerts
    assert result.note is not None and "elevenlabs" in result.note


async def test_empty_listings_are_refused_and_alarmed(monkeypatch: pytest.MonkeyPatch) -> None:
    alerts: list[str] = []
    monkeypatch.setattr(
        hosted_voices, "alert", lambda stage, code, **kw: alerts.append(kw["source"])
    )
    async with admin_session() as session:
        result = await sync_voice_catalogue(session, HostingEngine())
    assert result.written == 0 and alerts == ["engine", "byok"]


async def test_our_voice_provider_not_answering_keeps_the_clear_voices_it_read(
    hosted_rows: CatalogueRows, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The two rungs are two companies: Cartesia refusing its list must not take Sarvam's
    voices, read first, with it."""
    from apps.api.engine.vendor_http import EngineRejectedError

    monkeypatch.setattr(hosted_voices, "alert", lambda *a, **k: None)
    vendor_id = _clear_id()
    hosted_rows.track(f"engine:{vendor_id}")
    engine = HostingEngine(hosted=[HostedVoice(voice_id=vendor_id, label="P", source="engine")])

    async def _refused() -> Any:
        raise EngineRejectedError(status=502, vendor_error=None)

    engine.list_own_key_voices = _refused  # type: ignore[method-assign]
    async with admin_session() as session:
        result = await sync_voice_catalogue(session, engine)
    assert result.note == hosted_voices.STUDIO_NOT_READ_REASON
    assert result.written == 1


async def test_an_engine_running_our_voices_reads_no_hosted_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The other side: an engine that runs OUR voices never reaches the hosted sync."""

    async def _never(*a: Any, **k: Any) -> Any:
        raise AssertionError("the hosted sync ran on an engine that runs our voices")

    monkeypatch.setattr("apps.api.agents.voice_sync.sync_hosted_voices", _never)

    async with admin_session() as session:
        result = await sync_voice_catalogue(session, FakeEngine())
    assert result.skipped_reason is not None


# --- small pieces of the hosted catalogue -------------------------------------------


def test_the_rung_comes_from_the_billing_map_and_an_unsold_source_raises() -> None:
    from apps.api.billing.engine_minutes import client_rungs

    assert rung_of_source(ENGINE, "engine") == "clear"
    assert rung_of_source(ENGINE, "byok") == "studio"
    with pytest.raises(ValueError):
        rung_of_source("fake", "engine")
    assert hosted_voices.source_rate_key("engine", ENGINE) == "studio"
    assert hosted_voices.source_rate_key("byok", ENGINE) == "byok_llm_voice"
    assert client_rungs(ENGINE) == {"studio": "clear", "byok_llm_voice": "studio"}


def test_the_rate_card_holds_studio_back_until_our_voice_key_is_on() -> None:
    assert rungs_awaiting_setup(ENGINE, studio_ready=False) == frozenset({"studio"})
    assert rungs_awaiting_setup(ENGINE, studio_ready=True) == frozenset()
    assert rungs_awaiting_setup("fake", studio_ready=False) == frozenset()
    held = voice_tier_not_offered(ENGINE, studio_ready=False)
    assert held is not None and held[0] == "studio"
    assert voice_tier_not_offered(ENGINE, studio_ready=True) is None
    ours = voice_tier_not_offered("fake", studio_ready=False)
    assert ours is not None and ours[0] == "clear"


async def test_studio_is_on_sale_only_with_its_voices_listed_its_minute_attested_and_our_key_held(
    hosted_rows: CatalogueRows, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime

    from apps.api.billing import payment_routes
    from apps.api.core.settings import get_settings

    now = datetime.now(UTC)
    attested: set[str] = set()

    async def _attested(session: Any, *, engine: str, at: Any) -> frozenset[str]:
        return frozenset(attested)

    async def _listed(session: Any) -> bool:
        return listed

    monkeypatch.setattr(payment_routes, "attested_rate_keys", _attested)
    monkeypatch.setattr("apps.api.agents.studio_voices.studio_voices_listed", _listed)
    monkeypatch.setattr(get_settings(), "cartesia_api_key", None)
    listed = False
    async with admin_session() as session:
        assert not await payment_routes._studio_on_sale(session, engine="fake", at=now)
        assert not await payment_routes._studio_on_sale(session, engine=ENGINE, at=now)
        attested.add("byok_llm_voice")
        listed = True
        assert not await payment_routes._studio_on_sale(session, engine=ENGINE, at=now)
        monkeypatch.setattr(get_settings(), "cartesia_api_key", "ck-test")
        assert await payment_routes._studio_on_sale(session, engine=ENGINE, at=now)
        listed = False
        assert not await payment_routes._studio_on_sale(session, engine=ENGINE, at=now)


@pytest.mark.parametrize(
    ("voice_id", "accent", "note"),
    [
        ("engine:a", "hi", "Its own language is Hindi. It speaks others with that accent."),
        (
            "engine:a",
            "en-IN",
            "Its own language is English (India). It speaks others with that accent.",
        ),
        ("engine:a", None, "Speaks the agent's language."),
        ("byok:a", "te", "Speaks Telugu."),
        ("byok:a", "xx-YY", "Speaks xx-YY."),
        ("byok:a", None, "The voice provider does not say which language."),
    ],
)
def test_the_language_note(voice_id: str, accent: str | None, note: str) -> None:
    row = PlatformVoiceCatalogEntry(voice_id=voice_id, engine_voice_id="a", accent=accent)
    assert language_note(row) == note


async def test_a_row_that_is_not_hosted_reads_as_absent() -> None:
    assert parse_hosted_voice_id("sonic-3.5:x") is None
    async with admin_session() as session:
        with pytest.raises(ProblemError):
            await read_hosted_voice(session, "sonic-3.5:x")
        with pytest.raises(ProblemError):
            await read_hosted_voice(session, "engine:nowhere")


# --- the panel -----------------------------------------------------------------------


async def test_the_panel_says_it_does_not_apply_on_an_engine_that_hosts_nothing(
    admin: dict[str, str],
) -> None:
    with selected(FakeEngine()):
        async with _client() as http:
            listed = await http.get("/v1/ops/voices/hosted", headers=admin)
            added = await http.post(
                "/v1/ops/voices/hosted", headers=admin, json={"voice_id": "engine:x"}
            )
    assert listed.status_code == 200 and listed.json()["available"] is False
    assert added.json()["type"].rsplit("/", 1)[-1] == "voices_not_hosted"


async def test_a_client_cannot_reach_the_panel() -> None:
    async with _client() as http:
        response = await http.get(
            "/v1/ops/voices/hosted", headers={"Authorization": f"Bearer dev:client:{uuid.uuid4()}"}
        )
    assert response.status_code in {401, 403}


async def test_add_then_enable_puts_a_voice_on_offer(
    admin: dict[str, str], hosted_rows: CatalogueRows
) -> None:
    voice = await hosted_rows.add(
        "engine", origin="synced", state="disabled", label="Rakesh", vendor_id=_clear_id()
    )
    with selected(HostingEngine()):
        async with _client() as http:
            refused = await http.patch(
                "/v1/ops/voices/hosted", headers=admin, json={"voice_id": voice, "state": "enabled"}
            )
            added = await http.post(
                "/v1/ops/voices/hosted", headers=admin, json={"voice_id": voice}
            )
            enabled = await http.patch(
                "/v1/ops/voices/hosted", headers=admin, json={"voice_id": voice, "state": "enabled"}
            )
            disabled = await http.patch(
                "/v1/ops/voices/hosted",
                headers=admin,
                json={"voice_id": voice, "state": "disabled"},
            )
            listed = await http.get("/v1/ops/voices/hosted?scope=all", headers=admin)
    assert (
        refused.status_code == 422
        and refused.json()["type"].rsplit("/", 1)[-1] == "voice_not_added"
    )
    assert added.status_code == 201, added.text
    body = added.json()
    assert body["voice"]["added"] and not body["voice"]["offered"]
    assert body["voice"]["rung"] == "clear" and "preview" in body["next_step"]
    assert enabled.json()["voice"]["offered"] is True
    assert "can now be chosen" in enabled.json()["next_step"]
    assert "can no longer be chosen" in disabled.json()["next_step"]
    rows = {v["voice_id"]: v for v in listed.json()["voices"]}
    assert voice in rows and listed.json()["available"] is True
    assert await _audits("ops.hosted_voice_added") >= 1


async def _agent_on(voice: str, *, status: str, ref: str | None, name: str) -> None:
    """A fresh account whose agent uses `voice` in `status`, published when `ref` is set."""
    created = await create_org_with_receptionist(
        name=f"{name} Co",
        slug=f"vu-{uuid.uuid4().hex[:8]}",
        vertical_template="retail",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    async with tenant_session(created["id"]) as session:
        await session.execute(
            text(
                "UPDATE agents SET engine_voice_id = :v, status = :s, engine_agent_ref = :r, "
                "name = :n WHERE id = :a"
            ),
            {"v": voice, "s": status, "r": ref, "n": name, "a": created["agent_id"]},
        )


async def test_every_agent_on_a_voice_counts_and_an_archive_waits_for_none(
    admin: dict[str, str], hosted_rows: CatalogueRows
) -> None:
    """D-880, production 24 Oct 2026: a voice a READY agent used read "Not in use" and was
    archived from under it. Every non-deleted agent counts, by use, in every account."""
    voice = await hosted_rows.add("engine", label="Anusha", vendor_id=_clear_id())
    await _agent_on(voice, status="live", ref=f"ag_{uuid.uuid4().hex[:8]}", name="Ravi")
    await _agent_on(voice, status="paused", ref=f"ag_{uuid.uuid4().hex[:8]}", name="Anjali")
    await _agent_on(voice, status="draft", ref=None, name="Meena")
    unused = await hosted_rows.add("engine", label="Spare", vendor_id=_clear_id())
    with selected(HostingEngine()):
        async with _client() as http:
            listed = await http.get("/v1/ops/voices/hosted", headers=admin)
            agents = await http.get(
                "/v1/ops/voices/hosted/agents", headers=admin, params={"voice_id": voice}
            )
            archive = await http.patch(
                "/v1/ops/voices/hosted",
                headers=admin,
                json={"voice_id": voice, "state": "archived"},
            )
            disable = await http.patch(
                "/v1/ops/voices/hosted",
                headers=admin,
                json={"voice_id": voice, "state": "disabled"},
            )
            spare = await http.patch(
                "/v1/ops/voices/hosted",
                headers=admin,
                json={"voice_id": unused, "state": "archived"},
            )
    rows = {v["voice_id"]: v for v in listed.json()["voices"]}
    assert rows[voice]["used_by"] == {"live": 1, "ready": 1, "not_published": 1, "total": 3}
    assert rows[unused]["used_by"]["total"] == 0
    assert [(a["agent_name"], a["use"]) for a in agents.json()["agents"]] == [
        ("Ravi", "live"),
        ("Anjali", "ready"),
        ("Meena", "not_published"),
    ]
    assert archive.status_code == 422, archive.text
    refusal = archive.json()
    assert refusal["type"].rsplit("/", 1)[-1] == "voice_in_use"
    assert "Anjali (Anjali Co)" in refusal["detail"] and "3 agent(s)" in refusal["detail"]
    assert "another voice first" in refusal["remediation"]
    # Disabling is allowed while in use: the agents keep the voice.
    assert disable.status_code == 200 and disable.json()["voice"]["state"] == "disabled"
    assert "3 agent(s) on it keep it" in disable.json()["next_step"]
    assert spare.status_code == 200 and spare.json()["voice"]["state"] == "archived"


async def test_a_withdrawn_voice_cannot_be_added(
    admin: dict[str, str], hosted_rows: CatalogueRows
) -> None:
    voice = await hosted_rows.add("engine", origin="synced", withdrawn=True, vendor_id=_clear_id())
    with selected(HostingEngine()):
        async with _client() as http:
            response = await http.post(
                "/v1/ops/voices/hosted", headers=admin, json={"voice_id": voice}
            )
    assert response.json()["type"].rsplit("/", 1)[-1] == "voice_withdrawn"


async def test_an_added_voice_with_a_preview_says_enable_next(
    admin: dict[str, str], hosted_rows: CatalogueRows
) -> None:
    voice = await hosted_rows.add(
        "engine", origin="synced", state="disabled", preview=True, vendor_id=_clear_id()
    )
    with selected(HostingEngine()):
        async with _client() as http:
            added = await http.post(
                "/v1/ops/voices/hosted", headers=admin, json={"voice_id": voice}
            )
    assert added.json()["next_step"].endswith("Enable it to offer it to clients.")


# --- previews ----------------------------------------------------------------------------


async def test_an_uploaded_preview_must_be_mp3_or_wav(
    admin: dict[str, str], previews: dict[str, bytes], hosted_rows: CatalogueRows
) -> None:
    voice = await hosted_rows.add("engine")
    with selected(HostingEngine()):
        async with _client() as http:
            refused = await http.post(
                "/v1/ops/voices/hosted/preview",
                headers=admin,
                data={"voice_id": voice},
                files={"sample": ("a.ogg", b"OggS....", "audio/ogg")},
            )
            stored = await http.post(
                "/v1/ops/voices/hosted/preview",
                headers=admin,
                data={"voice_id": voice},
                files={"sample": ("a.wav", WAV, "audio/wav")},
            )
    assert refused.json()["type"].rsplit("/", 1)[-1] == "voice_preview_format"
    assert stored.status_code == 200, stored.text
    assert stored.json()["voice"]["preview_source"] == "upload"
    assert previews == {storage.voice_preview_key(voice): WAV}


def test_the_preview_sniff_reads_mp3_and_wav_only() -> None:
    assert routes.sniff_preview_type(MP3) == "audio/mpeg"
    assert routes.sniff_preview_type(b"\xff\xfb\x90\x00") == "audio/mpeg"
    assert routes.sniff_preview_type(WAV) == "audio/wav"
    assert routes.sniff_preview_type(b"OggS") is None


# --- the operator's preview player ---------------------------------------------------


@pytest.fixture
def stored_audio(monkeypatch: pytest.MonkeyPatch) -> dict[str, bytes | None]:
    objects: dict[str, bytes | None] = {}

    async def _read(key: str) -> bytes | None:
        return objects.get(key, MP3)

    monkeypatch.setattr(storage, "read_voice_preview", _read)
    return objects


async def test_an_operator_plays_any_hosted_voice_from_the_console(
    admin: dict[str, str], hosted_rows: CatalogueRows, stored_audio: dict[str, bytes | None]
) -> None:
    """Added or not, enabled or not: the console has no tenant, so it cannot use the client
    route, and an operator previews a voice BEFORE deciding to offer it."""
    synced = await hosted_rows.add("engine", origin="synced", state="disabled", preview=True)
    archived = await hosted_rows.add("byok", state="archived", preview=True)
    async with _client() as http:
        for voice_id in (synced, archived):
            response = await http.get(
                "/v1/ops/voices/hosted/preview", headers=admin, params={"voice_id": voice_id}
            )
            assert response.status_code == 200, response.text
            assert response.content == MP3
            assert response.headers["content-type"] == "audio/mpeg"
            assert response.headers["cache-control"] == "private, max-age=3600"


@pytest.mark.parametrize("case", ["no_preview", "unknown", "object_gone"])
async def test_an_operator_preview_that_cannot_be_served_is_a_404(
    admin: dict[str, str],
    hosted_rows: CatalogueRows,
    stored_audio: dict[str, bytes | None],
    case: str,
) -> None:
    if case == "no_preview":
        voice_id = await hosted_rows.add("engine")
    elif case == "unknown":
        voice_id = "engine:does-not-exist"
    else:
        voice_id = await hosted_rows.add("engine", preview=True)
        stored_audio[f"voice-previews/{voice_id}"] = None
    async with _client() as http:
        response = await http.get(
            "/v1/ops/voices/hosted/preview", headers=admin, params={"voice_id": voice_id}
        )
    assert response.status_code == 404


@pytest.mark.parametrize("token", [None, "client"])
async def test_the_operator_preview_refuses_a_client_and_nobody(
    hosted_rows: CatalogueRows, stored_audio: dict[str, bytes | None], token: str | None
) -> None:
    voice_id = await hosted_rows.add("engine", state="disabled", preview=True)
    headers = {"Authorization": f"Bearer dev:client:{uuid.uuid4()}"} if token == "client" else {}
    async with _client() as http:
        response = await http.get(
            "/v1/ops/voices/hosted/preview", headers=headers, params={"voice_id": voice_id}
        )
    assert response.status_code in {401, 403}


# --- the refresh note ------------------------------------------------------------------


async def test_a_listing_with_nothing_at_all_raises_the_empty_alarm(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    codes: list[str] = []
    monkeypatch.setattr(hosted_voices, "alert", lambda stage, code, **kw: codes.append(code))
    async with admin_session() as session:
        result = await sync_voice_catalogue(session, HostingEngine(key_state=OFF_KEY))
    assert codes == ["voice_catalogue_empty"]
    assert result.hosted is not None and result.hosted.engine_listed == 0


async def _refresh_on(engine: HostingEngine, admin: dict[str, str]) -> dict[str, Any]:
    with selected(engine):
        async with _client() as http:
            response = await http.post("/v1/ops/voices/refresh", headers=admin)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _voice(*, label: str = "V") -> HostedVoice:
    return HostedVoice(voice_id=_clear_id(), label=label, source="engine")


async def test_a_refresh_counts_the_clear_voices_and_says_why_studio_was_not_read(
    admin: dict[str, str], hosted_rows: CatalogueRows, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hosted_voices, "alert", lambda *a, **k: None)
    voices = [_voice(), _voice()]
    for voice in voices:
        hosted_rows.track(f"engine:{voice.voice_id}")
    body = await _refresh_on(HostingEngine(hosted=voices, key_state=OFF_KEY), admin)
    assert body["note"].startswith("2 Clear voice(s) listed.")
    assert f"Studio voices: {hosted_voices.STUDIO_KEY_OFF_REASON}." in body["note"]


async def test_a_voice_in_a_tier_the_adapter_does_not_read_is_named_in_the_refresh(
    admin: dict[str, str], hosted_rows: CatalogueRows, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hosted_voices, "alert", lambda *a, **k: None)
    voices = [_voice()]
    for voice in voices:
        hosted_rows.track(f"engine:{voice.voice_id}")
    engine = HostingEngine(hosted=voices, key_state=OFF_KEY)
    engine.unread_bands = {"studio_preview": 1}
    body = await _refresh_on(engine, admin)
    assert (
        "Also listed in a tier we do not read, so not cached or sellable: 1 in 'studio_preview'."
        in body["note"]
    )


async def test_a_refresh_of_an_empty_listing_does_not_blame_the_credential(
    admin: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hosted_voices, "alert", lambda *a, **k: None)
    body = await _refresh_on(HostingEngine(key_state=OFF_KEY), admin)
    assert "listed no voices at all" in body["note"]
    assert "credential" not in body["note"] and "previous catalogue" not in body["note"]


def test_the_refresh_sentences_on_an_engine_running_our_voices() -> None:
    """The other side: an engine with no hosted catalogue gets the plain catalogue note."""
    from apps.api.agents.voice_sync import VoiceSyncResult
    from apps.api.ops.routes import _voice_refresh_note

    empty = VoiceSyncResult(seen=3, written=0, pruned=None, complete=True)
    assert _voice_refresh_note(empty, in_force=405) == (
        "The voice platform returned no usable voices, so nothing was changed and the "
        "previous catalogue (405 voice(s)) is still being offered. Check the voice platform "
        "credential in the ops console, then try again."
    )
    done = VoiceSyncResult(seen=3, written=3, pruned=1, complete=True)
    assert _voice_refresh_note(done, in_force=3) == (
        "3 voice(s) cached and 1 withdrawn by the voice platform. 3 voice(s) are in the "
        "catalogue — a newly seen voice arrives disabled, so enable the ones clients should "
        "be able to choose."
    )
    assert empty.hosted is None


async def test_a_refresh_on_an_engine_that_runs_our_voices_gives_the_plain_note(
    admin: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.api.agents.voice_sync import VoiceSyncResult

    async def _sync(session: Any, engine: Any, **kw: Any) -> VoiceSyncResult:
        return VoiceSyncResult(seen=2, written=0, pruned=None, complete=True)

    monkeypatch.setattr("apps.api.ops.routes.sync_voice_catalogue", _sync)
    with selected(FakeEngine()):
        async with _client() as http:
            response = await http.post("/v1/ops/voices/refresh", headers=admin)
    body = response.json()
    assert body["note"].startswith("The voice platform returned no usable voices")
    assert "previous catalogue" in body["note"]


async def test_a_voice_no_engine_of_ours_speaks_cannot_be_added_or_enabled(
    admin: dict[str, str], hosted_rows: CatalogueRows
) -> None:
    """A platform voice that is not a Sarvam Clear voice was listed by the engine before
    Bolna: it is shown, and never sold."""
    old = await hosted_rows.add("engine", origin="synced", state="disabled", label="Anjali")
    added_old = await hosted_rows.add("engine", state="disabled", label="Kept")
    with selected(HostingEngine()):
        async with _client() as http:
            refused = await http.post(
                "/v1/ops/voices/hosted", headers=admin, json={"voice_id": old}
            )
            enable = await http.patch(
                "/v1/ops/voices/hosted",
                headers=admin,
                json={"voice_id": added_old, "state": "enabled"},
            )
            listed = await http.get("/v1/ops/voices/hosted?scope=all", headers=admin)
    assert refused.status_code == 422
    assert refused.json()["type"].rsplit("/", 1)[-1] == "voice_not_sold"
    assert enable.json()["type"].rsplit("/", 1)[-1] == "voice_not_sold"
    assert (await _entry(old)).origin == "synced"
    row = {v["voice_id"]: v for v in listed.json()["voices"]}[old]
    assert (row["sold"], row["rung"]) == (False, None)
    assert "Anjali is not spoken on calls any more" in row["not_sold_reason"]
