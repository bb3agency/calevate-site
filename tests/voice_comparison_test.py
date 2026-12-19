"""The blind Cartesia / Sarvam voice comparison (D-946): admin only, no client touched.

Both providers are ours on an engine that runs on our own keys: a Clear voice is Sarvam's and a
Studio voice Cartesia's, and the engine speaks either through its provider. A round pairs every
Cartesia voice with every Sarvam voice on every sentence; what the page renders before the
round is finished names no voice and no provider. Clips are cached, so a pair heard twice costs
the provider nothing more.
"""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from typing import Any
from uuid import UUID

import pytest
from apps.api.agents.hosted_voices import hosted_voice_id
from apps.api.core.platform_config import is_secret_key
from apps.api.db.session import admin_session
from apps.api.engine.catalogue import (
    HostedVoiceListing,
    OwnVoiceKeyState,
    PreviewAudio,
)
from apps.api.engine.fake import FakeEngine
from apps.api.main import app
from apps.api.ops import voice_comparison as vc
from apps.api.ops.secret_probes import PROBES
from apps.api.ops.secret_service import manageable_secret_keys
from apps.workers import storage
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from whyb_shared.engine import ByokVoiceTuning

MP3 = b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\x00" * 64
WAV = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 32
#: Two Clear (Sarvam) voices, as our own-key engines name them.
SARVAM_IDS = [
    f"bulbul:v3:anushka-{uuid.uuid4().hex[:6]}",
    f"bulbul:v3:abhilash-{uuid.uuid4().hex[:6]}",
]


class OwnKeysEngine(FakeEngine):
    """An engine on our own keys that hosts voices: Sarvam speaks WAV and Cartesia MP3, and
    every line it is asked to speak is recorded."""

    def __init__(self) -> None:
        super().__init__(name="bolna")
        self.previews: list[str] = []
        self.preview_lines: list[tuple[str | None, str | None]] = []

    async def list_hosted_voices(self) -> HostedVoiceListing:
        return HostedVoiceListing()

    async def list_own_key_voices(self) -> HostedVoiceListing:
        return HostedVoiceListing()

    async def preview_own_key_voice(
        self,
        *,
        voice_id: str,
        text: str | None,
        language: str | None,
        tuning: ByokVoiceTuning | None = None,
    ) -> PreviewAudio:
        self.previews.append(voice_id)
        self.preview_lines.append((text, language))
        if voice_id in SARVAM_IDS:
            return PreviewAudio(data=WAV, content_type="audio/wav")
        return PreviewAudio(data=MP3, content_type="audio/mpeg")

    async def own_key_state(self) -> OwnVoiceKeyState:
        return OwnVoiceKeyState(
            enabled=True, scope="voice", complete=True, using="own", voice_provider="cartesia"
        )

    async def set_agent_own_voice_key(self, ref: str, *, on: bool) -> None:
        return None


@contextmanager
def selected(instance: FakeEngine) -> Iterator[FakeEngine]:
    """Make `get_engine()` answer `instance`."""
    import apps.api.engine as engine_module

    previous = dict(engine_module._instances)
    engine_module._instances["fake"] = instance
    try:
        yield instance
    finally:
        engine_module._instances.clear()
        engine_module._instances.update(previous)


async def _catalogue_row(source: str, provider: str, vendor_id: str, label: str) -> str:
    voice_id = hosted_voice_id(source, vendor_id)  # type: ignore[arg-type]
    async with admin_session() as session:
        await session.execute(
            text(
                "INSERT INTO platform_voice_catalog (voice_id, engine_voice_id, label, "
                "tts_model, provider, languages, is_custom, synced_at, curation_state, origin, "
                "accent) VALUES (:id, :vendor, :label, :source, :provider, "
                "ARRAY['te-IN'], false, now(), 'enabled', 'operator', 'te')"
            ),
            {
                "id": voice_id,
                "vendor": vendor_id,
                "label": label,
                "source": source,
                "provider": provider,
            },
        )
    return voice_id


async def _drop_rows(ids: list[str]) -> None:
    async with admin_session() as session:
        await session.execute(
            text("DELETE FROM platform_voice_catalog WHERE voice_id = ANY(:ids)"), {"ids": ids}
        )


@pytest.fixture
async def cartesia_rows() -> AsyncIterator[list[str]]:
    vendor_ids = [f"car{uuid.uuid4().hex[:8]}", f"car{uuid.uuid4().hex[:8]}"]
    ids = [
        await _catalogue_row("byok", "cartesia", vendor, f"Cartesia {i}")
        for i, vendor in enumerate(vendor_ids)
    ]
    yield vendor_ids
    await _drop_rows(ids)


@pytest.fixture
async def sarvam_rows() -> AsyncIterator[list[str]]:
    ids = [
        await _catalogue_row("engine", "sarvam", vendor, label)
        for vendor, label in zip(SARVAM_IDS, ("Anushka", "Abhilash"), strict=True)
    ]
    yield SARVAM_IDS
    await _drop_rows(ids)


@pytest.fixture
def clips(monkeypatch: pytest.MonkeyPatch) -> dict[str, bytes]:
    stored: dict[str, bytes] = {}

    async def _store(*, key: str, data: bytes, content_type: str) -> str:
        stored[key] = data
        return key

    async def _read(key: str) -> bytes | None:
        return stored.get(key)

    monkeypatch.setattr(storage, "store_voice_preview", _store)
    monkeypatch.setattr(storage, "read_voice_preview", _read)
    return stored


@pytest.fixture
async def admin() -> AsyncIterator[dict[str, str]]:
    from apps.api.db.session import untenanted_session

    admin_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                "VALUES (:id, 'Ops', 'superadmin', now(), now())"
            ),
            {"id": admin_id},
        )
    yield {"Authorization": f"Bearer dev:admin:{admin_id}"}


def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://api")


# --- the credential and readiness ---------------------------------------------------------------


def test_the_sarvam_voice_key_is_a_sealed_console_credential_with_a_probe() -> None:
    """A secret the console seals and rotates, never a config value, with the same Sarvam probe
    the extraction key has."""
    assert is_secret_key("sarvam_voice_api_key")
    assert "sarvam_voice_api_key" in manageable_secret_keys()
    assert PROBES["sarvam_voice_api_key"].url == PROBES["sarvam_api_key"].url


async def test_set_up_names_each_key_still_missing(
    admin: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.api.core.settings import get_settings

    monkeypatch.setattr(get_settings(), "sarvam_voice_api_key", None)
    monkeypatch.setattr(get_settings(), "cartesia_api_key", "sk_car_test")
    monkeypatch.setattr(get_settings(), "gnani_api_key", None)
    async with _client() as http:
        body = (await http.get("/v1/ops/voice-comparison/setup", headers=admin)).json()
    assert [body[f"{who}_ready"] for who in ("sarvam", "cartesia", "gnani")] == [False, True, False]
    assert body["steps"] == [
        "Save the Sarvam Voice API Key in Settings, Credentials.",
        "Save the Gnani API Key in Settings, Credentials.",
    ]


async def test_the_voices_are_the_clear_and_studio_rows_of_the_catalogue(
    admin: dict[str, str], cartesia_rows: list[str], sarvam_rows: list[str]
) -> None:
    with selected(OwnKeysEngine()):
        async with _client() as http:
            response = await http.get("/v1/ops/voice-comparison/voices", headers=admin)
    body = response.json()
    assert set(sarvam_rows) <= {v["vendor_id"] for v in body["sarvam"]}
    assert set(cartesia_rows) <= {v["vendor_id"] for v in body["cartesia"]}


async def test_an_engine_not_on_our_own_keys_cannot_compare(admin: dict[str, str]) -> None:
    async with _client() as http:
        response = await http.get("/v1/ops/voice-comparison/voices", headers=admin)
    assert response.json()["type"].rsplit("/", 1)[-1] == "voices_not_hosted"


async def test_the_default_sentences_are_our_telugu_spoken_style_lines(
    admin: dict[str, str],
) -> None:
    async with _client() as http:
        response = await http.get("/v1/ops/voice-comparison/sentences", headers=admin)
    sentences = response.json()["sentences"]
    assert 5 <= len(sentences) <= vc.MAX_SENTENCES
    assert all(len(s) <= vc.MAX_SENTENCE_CHARS for s in sentences)
    # Our Telugu lines, and the number rules' phrases (English words, D-861 reversed for
    # Telugu on 20 Nov 2026) are among them.
    assert any(any("ఀ" <= ch <= "౿" for ch in s) for s in sentences)
    assert any("rupees" in s for s in sentences)


def test_every_pair_crosses_providers_and_the_sides_are_drawn() -> None:
    trials = vc.plan_trials([2, 3, 0], 4)
    assert len(trials) == 2 * 3 * 4
    for _, a, b in trials:
        assert (a < 2) != (b < 2)
    assert any(a < 2 for _, a, _ in trials) and any(a >= 2 for _, a, _ in trials)


# --- a round, end to end -------------------------------------------------------------------


async def _round(
    http: AsyncClient, admin: dict[str, str], cartesia: list[str], sentences: list[str]
) -> dict[str, Any]:
    response = await http.post(
        "/v1/ops/voice-comparison/rounds",
        headers=admin,
        json={
            "title": "Telugu test",
            "cartesia_voice_ids": cartesia,
            "sarvam_voice_ids": [SARVAM_IDS[0]],
            "sentences": sentences,
        },
    )
    assert response.status_code == 201, response.text
    return dict(response.json())


async def _drop(round_id: str) -> None:
    from apps.api.db.session import admin_session

    async with admin_session() as session:
        await session.execute(
            text("DELETE FROM platform_voice_comparison_rounds WHERE id = :id"),
            {"id": UUID(round_id)},
        )


async def test_the_page_is_blind_until_the_round_is_finished(
    admin: dict[str, str],
    cartesia_rows: list[str],
    sarvam_rows: list[str],
    clips: dict[str, bytes],
) -> None:
    engine = OwnKeysEngine()
    sentences = ["నమస్కారం అండి", "వన్ ట్వంటీ రూపీస్"]
    with selected(engine):
        async with _client() as http:
            created = await _round(http, admin, cartesia_rows, sentences)
            try:
                read = (
                    await http.get(
                        f"/v1/ops/voice-comparison/rounds/{created['id']}", headers=admin
                    )
                ).json()
                early = await http.get(
                    f"/v1/ops/voice-comparison/rounds/{created['id']}/summary", headers=admin
                )
                early_csv = await http.get(
                    f"/v1/ops/voice-comparison/rounds/{created['id']}/export", headers=admin
                )
            finally:
                await _drop(created["id"])
    assert created["pairs"] == 2 * 1 * 2 == len(read["trials"])
    rendered = str(created) + str(read)
    for secret in (*cartesia_rows, *SARVAM_IDS, "Anushka", "Cartesia 0", "provider", "vendor"):
        assert secret not in rendered
    assert set(read["trials"][0]) == {
        "id",
        "position",
        "sentence",
        "rating_a",
        "rating_b",
        "preference",
        "rated",
    }
    assert early.status_code == 409 and early_csv.status_code == 409


async def test_rating_finishing_revealing_and_exporting_a_round(
    admin: dict[str, str],
    cartesia_rows: list[str],
    sarvam_rows: list[str],
    clips: dict[str, bytes],
) -> None:
    engine = OwnKeysEngine()
    sentence = "వన్ ట్వంటీ రూపీస్"
    with selected(engine):
        async with _client() as http:
            created = await _round(http, admin, cartesia_rows[:1], [sentence])
            round_id = created["id"]
            try:
                (trial,) = created["trials"]
                url = f"/v1/ops/voice-comparison/trials/{trial['id']}"
                a = await http.get(f"{url}/audio", headers=admin, params={"side": "a"})
                b = await http.get(f"{url}/audio", headers=admin, params={"side": "b"})
                again = await http.get(f"{url}/audio", headers=admin, params={"side": "a"})
                unfinished = await http.post(
                    f"/v1/ops/voice-comparison/rounds/{round_id}/finish", headers=admin
                )
                bad = await http.put(
                    url, headers=admin, json={"rating_a": 6, "rating_b": 3, "preference": "a"}
                )
                rated = await http.put(
                    url, headers=admin, json={"rating_a": 4, "rating_b": 2, "preference": "a"}
                )
                finished = await http.post(
                    f"/v1/ops/voice-comparison/rounds/{round_id}/finish", headers=admin
                )
                late = await http.put(
                    url, headers=admin, json={"rating_a": 1, "rating_b": 1, "preference": "b"}
                )
                summary = await http.get(
                    f"/v1/ops/voice-comparison/rounds/{round_id}/summary", headers=admin
                )
                exported = await http.get(
                    f"/v1/ops/voice-comparison/rounds/{round_id}/export", headers=admin
                )
                audits = await _audit_counts(round_id, str(trial["id"]))
            finally:
                await _drop(round_id)
    # One clip per side, spoken once each and then served from the cache.
    assert len(engine.previews) == 2
    assert {a.headers["content-type"], b.headers["content-type"]} == {"audio/mpeg", "audio/wav"}
    assert again.content == a.content
    assert all(line == (sentence, "te-IN") for line in engine.preview_lines)
    assert unfinished.status_code == 409
    assert bad.status_code == 422
    assert rated.status_code == 200 and rated.json()["rated"] is True
    assert finished.json()["finished_at"] is not None
    assert late.status_code == 409
    body = summary.json()
    assert all(voice["made_ms"] is not None for voice in body["voices"]), "timed as it was spoken"
    by_provider = {p["provider"]: p for p in body["providers"]}
    preferred_provider = next(v["provider"] for v in body["voices"] if v["preferred"] == 1)
    assert by_provider[preferred_provider]["mean_naturalness"] == 4.0
    assert by_provider["sarvam"]["characters"] == len(sentence)
    assert by_provider["cartesia"]["characters"] == len(sentence)
    rows = list(csv.DictReader(io.StringIO(exported.text)))
    assert exported.headers["content-type"].startswith("text/csv")
    assert len(rows) == 1 and rows[0]["preferred_provider"] == preferred_provider
    assert rows[0]["naturalness_a"] == "4" and rows[0]["sentence"] == sentence
    assert audits == {
        "ops.voice_comparison_started": 1,
        "ops.voice_comparison_rated": 1,
        "ops.voice_comparison_finished": 1,
        "ops.voice_comparison_exported": 1,
    }


async def test_the_two_clear_companies_can_be_compared_with_each_other(
    admin: dict[str, str], sarvam_rows: list[str], clips: dict[str, bytes]
) -> None:
    vendor, sentence = "gnani-v3-lakshmi", "వన్ ట్వంటీ రూపీస్"
    listed = [hosted_voice_id("engine", vendor)]
    await _drop_rows(listed)
    await _catalogue_row("engine", "gnani", vendor, "Lakshmi")
    with selected(OwnKeysEngine()):
        async with _client() as http:
            created = (
                await http.post(
                    "/v1/ops/voice-comparison/rounds",
                    headers=admin,
                    json={"gnani_voice_ids": [vendor], "sarvam_voice_ids": SARVAM_IDS}
                    | {"cartesia_voice_ids": [], "sentences": [sentence], "language": "te-IN"},
                )
            ).json()
            round_id = created["id"]
            try:
                for trial in created["trials"]:
                    url = f"/v1/ops/voice-comparison/trials/{trial['id']}"
                    for side in ("a", "b"):
                        await http.get(f"{url}/audio", headers=admin, params={"side": side})
                    rating = {"rating_a": 3, "rating_b": 3, "preference": "none"}
                    await http.put(url, headers=admin, json=rating)
                await http.post(f"/v1/ops/voice-comparison/rounds/{round_id}/finish", headers=admin)
                summary = (
                    await http.get(
                        f"/v1/ops/voice-comparison/rounds/{round_id}/summary", headers=admin
                    )
                ).json()
            finally:
                await _drop(round_id)
                await _drop_rows(listed)
    assert created["pairs"] == 2 and created["gnani_voices"] == 1, "never Sarvam against itself"
    spoken = {p["provider"]: p["characters"] for p in summary["providers"]}
    assert spoken["gnani"] == len(sentence), "one clip, heard in both pairs"
    assert spoken["sarvam"] == 2 * len(sentence)


async def _audit_counts(round_id: str, trial_id: str) -> dict[str, int]:
    """This round's and this pair's audit rows, by action."""
    from apps.api.db.session import untenanted_session

    async with untenanted_session() as session:
        rows = (
            await session.execute(
                text(
                    "SELECT action, count(*) FROM audit_log "
                    "WHERE object_id IN (:r, :t) GROUP BY action"
                ),
                {"r": round_id, "t": trial_id},
            )
        ).all()
    return {str(r[0]): int(r[1]) for r in rows}


async def test_a_round_with_an_unlisted_voice_is_refused(
    admin: dict[str, str], cartesia_rows: list[str], sarvam_rows: list[str]
) -> None:
    with selected(OwnKeysEngine()):
        async with _client() as http:
            response = await http.post(
                "/v1/ops/voice-comparison/rounds",
                headers=admin,
                json={
                    "cartesia_voice_ids": cartesia_rows[:1],
                    "sarvam_voice_ids": ["not-a-sarvam-voice"],
                    "sentences": ["నమస్కారం"],
                },
            )
    assert response.json()["type"].rsplit("/", 1)[-1] == "voice_comparison_unknown_voice"


async def test_a_client_cannot_reach_the_comparison() -> None:
    client = {"Authorization": f"Bearer dev:client:{uuid.uuid4()}"}
    async with _client() as http:
        for path in ("/setup", "/voices", "/sentences", "/rounds"):
            response = await http.get(f"/v1/ops/voice-comparison{path}", headers=client)
            assert response.status_code in {401, 403}, path


def test_a_csv_cell_cannot_start_a_formula() -> None:
    from types import SimpleNamespace
    from typing import cast

    round_ = SimpleNamespace(
        voices=[
            {"provider": "cartesia", "vendor_id": "c", "label": "=HYPERLINK()"},
            {"provider": "sarvam", "vendor_id": "s", "label": "S"},
        ],
        sentences=["=1+1"],
    )
    trial = SimpleNamespace(
        position=1,
        sentence_index=0,
        voice_a=0,
        voice_b=1,
        rating_a=3,
        rating_b=3,
        preference="none",
        rated_at=None,
        rated_by=None,
    )
    out = vc.export_csv(cast(Any, round_), [cast(Any, trial)])
    assert "\n=1+1" not in out and ",=HYPERLINK" not in out
