"""Gnani's voices on the Clear level, seen from the API: the catalogue and what is sent, who is
offered them and when, and the engine switch. The calls and the money are in
`tests/gnani_calls_test.py`."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any

import httpx
import pytest
from apps.api.agents import engine_voices, gnani_offer
from apps.api.agents.hosted_voices import (
    hosted_voice_id,
    hosted_voice_unofferable_reason,
    list_hosted_voices,
    offered_hosted_voices,
    speaks_here,
    sync_hosted_voices,
)
from apps.api.billing.cost_attestations import GNANI_VOICE_SUBJECT
from apps.api.core.errors import ProblemError
from apps.api.core.settings import get_settings
from apps.api.db.session import admin_session, tenant_session, untenanted_session
from apps.api.engine import gnani_voices, on_engine
from apps.api.engine.own_stack import GNANI_PROVIDER, gnani_voice_of
from apps.api.engine.pipecat import PipecatEngine
from apps.api.healer import voice as healer_voice
from apps.api.ops.config_service import set_value
from apps.api.ops.secret_probes import PROBES
from sqlalchemy import text
from tests.agent_lifecycle_test import _tenant
from tests.hosted_voice_fakes import CatalogueRows
from whyb_shared import gnani_speech
from whyb_shared.engine import AgentConfig

pytestmark = pytest.mark.rls

#: Lakshmi is a woman's voice and Arko a man's.
WOMAN, MAN = "gnani-v3-lakshmi", "gnani-v3-arko"
EVERY_PRICE = frozenset({"studio", "byok_llm_voice", GNANI_VOICE_SUBJECT})


@pytest.fixture
def switched_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "gnani_api_key", "gn-test")
    monkeypatch.setattr(get_settings(), "gnani_voices_enabled", True)


@pytest.fixture
async def rows() -> AsyncIterator[CatalogueRows]:
    made = CatalogueRows()
    yield made
    await made.cleanup()


async def gnani_row(rows: CatalogueRows, vendor: str, **more: Any) -> str:
    async with admin_session() as session:
        # A catalogue sync in another file lists the same voice and leaves it.
        await session.execute(
            text("DELETE FROM platform_voice_catalog WHERE voice_id = :v"),
            {"v": hosted_voice_id("engine", vendor)},
        )
    voice_id = await rows.add("engine", vendor_id=vendor, label=vendor, accent=None, **more)
    async with admin_session() as session:
        await session.execute(
            text(
                "UPDATE platform_voice_catalog SET provider = 'gnani', gender = :g "
                "WHERE voice_id = :v"
            ),
            {"v": voice_id, "g": gnani_voices.catalogue()[vendor].gender},
        )
    return voice_id


# --- the catalogue and the wire -------------------------------------------------------------


def test_the_catalogue_is_the_published_one_and_every_id_names_its_model() -> None:
    by_model: dict[str, int] = {}
    for voice_id, voice in gnani_voices.catalogue().items():
        spoken = gnani_voice_of(voice_id)
        assert spoken is not None and spoken.provider == GNANI_PROVIDER
        assert spoken.voice_id == voice.label and voice.gender in ("female", "male")
        by_model[spoken.model] = by_model.get(spoken.model, 0) + 1
        # A v2.5 voice is recommended for one language; a v3.0 one speaks them all alike.
        assert (voice.language is None) == (spoken.model == "timbre-v3.0")
    assert by_model == {"timbre-v3.0": 34, "timbre-v2.5": 42}


@pytest.mark.parametrize(
    ("model", "dial", "sent"),
    [
        ("timbre-v3.0", None, 1.0),
        ("timbre-v3.0", 0.85, 0.8),
        ("timbre-v3.0", 1.05, 1.0),
        ("timbre-v3.0", 1.5, 1.2),
        ("timbre-v2.5", 0.7, 0.85),
        ("timbre-v2.5", 1.05, 1.05),
        ("timbre-v2.5", 2.0, 1.15),
    ],
)
def test_the_speed_sent_is_one_the_model_takes(model: str, dial: float | None, sent: float) -> None:
    assert gnani_speech.speed_for(model, dial) == sent


@pytest.mark.parametrize(
    ("written", "sent"),
    [
        # Four and six bare digits are read as a code there, so an amount is grouped.
        ("It is 1500 rupees.", "It is 1,500 rupees."),
        ("It is 250000 rupees.", "It is 2,50,000 rupees."),
        ("ధర 1500 రూపాయలు.", "ధర 1,500 రూపాయలు."),
        ("कीमत 2500 रुपये है।", "कीमत 2,500 रुपये है।"),
        ("It is 1500/-.", "It is 1,500/-."),
        # What it reads rightly as it stands.
        ("It is ₹2,50,000.", "It is ₹2,50,000."),
        ("Your OTP is 482913.", "Your OTP is 482913."),
        ("Call 9 8 7 6 5, 4 3 2 1 0.", "Call 9 8 7 6 5, 4 3 2 1 0."),
        ("Come on 15/03/2026 at 5:30 PM.", "Come on 15/03/2026 at 5:30 PM."),
        ("Ask for Dr. Varsha at Anna Nagar.", "Ask for Dr. Varsha at Anna Nagar."),
        # An audio tag is performed as a sound, and nobody asked for one.
        ("Sure <laugh> sir", "Sure  laugh  sir"),
    ],
)
def test_figures_reach_it_in_a_form_its_numbers_page_reads_rightly(written: str, sent: str) -> None:
    assert gnani_speech.readable(written) == sent


def test_a_text_longer_than_it_takes_is_cut_where_a_sentence_ends() -> None:
    sentence = "We are open from nine to six on every day of the week. "
    whole = (sentence * 60).strip()
    cut = gnani_speech.parts(whole)
    assert len(cut) == 2 and all(len(part) <= gnani_speech.TEXT_MAX for part in cut)
    assert cut[0].endswith("week.") and " ".join(cut) == whole
    assert gnani_speech.parts("a" * 3000) == ["a" * 2048, "a" * 952]
    assert gnani_speech.parts("Hello.") == ["Hello."]


def test_a_language_it_does_not_name_is_left_to_it() -> None:
    def language(tag: str) -> object:
        return gnani_speech.request(
            "Hello", voice="Lakshmi", model="timbre-v3.0", language=tag, speed=None, audio={}
        )["language"]

    assert (language("te-IN"), language("or-IN")) == ("te-IN", "auto")


async def test_a_preview_is_asked_of_gnani_and_refused_by_name_without_a_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[httpx.Request] = []

    def vendor(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return httpx.Response(200, content=b"ID3audio", headers={"content-type": "audio/mpeg"})

    gnani_voices.set_gnani_client(
        httpx.AsyncClient(transport=httpx.MockTransport(vendor), base_url="https://vendor.test")
    )
    engine = PipecatEngine()
    try:
        monkeypatch.setattr(get_settings(), "gnani_api_key", None)
        with pytest.raises(ProblemError) as refused:
            await engine.preview_own_key_voice(voice_id=WOMAN, text="Hello", language="te-IN")
        assert refused.value.code == "engine_not_configured" and not asked
        # A key alone is enough to listen: the switch is for calls and for clients.
        monkeypatch.setattr(get_settings(), "gnani_api_key", "gn-test")
        audio = await engine.preview_own_key_voice(voice_id=WOMAN, text="Hello", language="te-IN")
        with pytest.raises(ProblemError) as unknown:
            await gnani_voices.speak(voice_id="gnani-v3-nobody", text="Hi", language=None)
        assert unknown.value.code == "engine_voice_not_in_catalogue"
    finally:
        gnani_voices.set_gnani_client(None)
    assert audio.data == b"ID3audio"
    sent = json.loads(asked[0].content)
    assert asked[0].headers["X-API-Key-ID"] == "gn-test"
    assert (sent["voice"], sent["model"], sent["language"]) == ("Lakshmi", "timbre-v3.0", "te-IN")
    assert sent["audio_config"]["container"] == "mp3"


def test_the_key_is_checked_by_the_least_gnani_sells() -> None:
    probe = PROBES["gnani_api_key"]
    assert probe.method == "POST" and probe.headers("k") == {"X-API-Key-ID": "k"}
    assert probe.body is not None and len(probe.body["text"]) <= 2


# --- who is offered them ----------------------------------------------------------------------


async def test_only_our_own_loop_speaks_them_and_only_the_switch_offers_them(
    rows: CatalogueRows, monkeypatch: pytest.MonkeyPatch
) -> None:
    voice_id = await gnani_row(rows, WOMAN)
    assert speaks_here("pipecat", voice_id) and not speaks_here("bolna", voice_id)

    async def offered(engine: str, tenant_id: uuid.UUID | None = None) -> set[str]:
        with on_engine(engine):  # type: ignore[arg-type]
            async with untenanted_session() as session:
                rows = await offered_hosted_voices(session, tenant_id=tenant_id)
                return {row.voice_id for row in rows}

    assert voice_id not in await offered("pipecat"), "off until an operator switches it on"
    monkeypatch.setattr(get_settings(), "gnani_voices_enabled", True)
    assert voice_id not in await offered("pipecat"), "and has saved the key"
    monkeypatch.setattr(get_settings(), "gnani_api_key", "gn-test")
    assert voice_id in await offered("pipecat")
    assert voice_id not in await offered("bolna")


async def test_a_voice_is_chosen_only_when_every_part_of_its_cost_is_attested(
    rows: CatalogueRows, switched_on: None
) -> None:
    voice_id = await gnani_row(rows, WOMAN)
    with on_engine("pipecat"):
        async with untenanted_session() as session:
            (row,) = [r for r in await list_hosted_voices(session) if r.voice_id == voice_id]

        def why(*attested: str, audience: Any = "admin") -> str | None:
            return hosted_voice_unofferable_reason(
                row,
                attested=frozenset(attested),
                voice_key_priced=False,
                platform="our own call loop",
                audience=audience,
            )

        assert why(*EVERY_PRICE) is None
        assert "1,000 characters" in (why("studio", "byok_llm_voice") or "")
        assert "Studio minute" in (why("studio", GNANI_VOICE_SUBJECT) or "")
        assert "'studio'" in (why() or "")
        # A client is never told which company speaks (D-679).
        said = why(audience="client")
        assert said is not None and "Gnani" not in said


async def test_the_sync_lists_both_companies_and_each_withdraws_only_its_own(
    rows: CatalogueRows,
) -> None:
    gone = hosted_voice_id("engine", "gnani-v3-gone")
    async with admin_session() as session:
        await session.execute(
            text(
                "INSERT INTO platform_voice_catalog (voice_id, engine_voice_id, label, tts_model, "
                "provider, languages, is_custom, synced_at, curation_state, origin, vendor_band) "
                "VALUES (:v, 'gnani-v3-gone', 'Gone', 'engine', 'gnani', ARRAY['te-IN'], false, "
                "now(), 'enabled', 'operator', 'studio')"
            ),
            {"v": gone},
        )
    rows.ids.append(gone)
    engine = PipecatEngine()
    listed = [
        hosted_voice_id("engine", voice.voice_id)
        for voice in (await engine.list_hosted_voices()).voices
    ]
    async with untenanted_session() as session:
        before = {r.voice_id for r in await list_hosted_voices(session, scope="all")}
    rows.ids.extend(voice for voice in listed if voice not in before)
    with on_engine("pipecat"):
        async with admin_session() as session:
            await sync_hosted_voices(session, engine, engine_name="pipecat")
        async with untenanted_session() as session:
            held = {r.voice_id: r for r in await list_hosted_voices(session, scope="all")}
    gnani = held[hosted_voice_id("engine", WOMAN)]
    assert gnani.provider == "gnani" and gnani.gender == "female"
    assert gnani.language_note == "Speaks the agent's language."
    assert held[gone].withdrawn_at is not None
    sarvam = [r for r in held.values() if r.provider == "sarvam" and r.voice_id in listed]
    assert sarvam and all(r.withdrawn_at is None for r in sarvam)


async def test_the_backup_engine_gives_the_agent_a_sarvam_voice_of_the_same_gender(
    rows: CatalogueRows, monkeypatch: pytest.MonkeyPatch, switched_on: None
) -> None:
    """D-1097: the switch breaks nothing, and the agent has its own voice back afterwards."""

    async def every_key(*_a: Any, **_kw: Any) -> frozenset[str]:
        return EVERY_PRICE

    monkeypatch.setattr(engine_voices, "attested_rate_keys", every_key)
    man = await gnani_row(rows, MAN)
    for vendor, gender in (("sarvam-v3-ab", "female"), ("sarvam-v3-cd", "male")):
        made = await rows.add("engine", vendor_id=f"{vendor}{uuid.uuid4().hex[:6]}", accent=None)
        async with admin_session() as session:
            await session.execute(
                text("UPDATE platform_voice_catalog SET gender = :g WHERE voice_id = :v"),
                {"g": gender, "v": made},
            )
    tenant_id, agent_id, _ = await _tenant()

    async def settle(engine: str, voice: str) -> str:
        with on_engine(engine):  # type: ignore[arg-type]
            async with tenant_session(tenant_id) as session:
                chosen = await engine_voices.settle_voice(
                    session,
                    tenant_id=tenant_id,
                    agent_id=agent_id,
                    voice_id=voice,
                    language="te-IN",
                )
        assert chosen is not None
        return chosen

    moved = await settle("bolna", man)
    assert moved.startswith("engine:sarvam-")
    async with untenanted_session() as session:
        (spoken,) = [
            r for r in await list_hosted_voices(session, scope="all") if r.voice_id == moved
        ]
    assert spoken.gender == "male"
    assert await settle("pipecat", man) == man


async def test_the_switch_is_refused_until_nothing_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    nothing = gnani_offer.GnaniReadiness(
        enabled=False,
        key_saved=False,
        price_inr_per_kchar=None,
        minutes_attested=False,
        voices_on=0,
        disclosed=False,
    )
    assert len(nothing.missing) == 5 and not nothing.ready

    async def none_done(_session: Any) -> gnani_offer.GnaniReadiness:
        return nothing

    monkeypatch.setattr(gnani_offer, "gnani_readiness", none_done)
    async with untenanted_session() as session:
        with pytest.raises(ProblemError) as refused:
            await set_value(
                session,
                key="gnani_voices_enabled",
                value=True,
                actor_id=uuid.uuid4(),
                note="testing",
                expected_revision=0,
            )
        # Off is always allowed.
        await gnani_offer.assert_gnani_may_switch_on(session, False)
    assert refused.value.code == "gnani_voices_not_ready"
    assert "Gnani API key" in (refused.value.remediation or "")

    async def all_done(_session: Any) -> gnani_offer.GnaniReadiness:
        return gnani_offer.GnaniReadiness(
            enabled=False,
            key_saved=True,
            price_inr_per_kchar=Decimal("1.80"),
            minutes_attested=True,
            voices_on=1,
            disclosed=True,
        )

    monkeypatch.setattr(gnani_offer, "gnani_readiness", all_done)
    async with untenanted_session() as session:
        await gnani_offer.assert_gnani_may_switch_on(session, True)


# --- when a voice goes wrong for callers --------------------------------------------------------


def test_the_two_clear_companies_fail_apart() -> None:
    gnani = healer_voice.failure_domain(f"engine:{WOMAN}")
    assert gnani == healer_voice.failure_domain(f"engine:{MAN}")
    assert gnani != healer_voice.failure_domain("engine:sarvam-v3-priya")
    assert healer_voice.rung_of(f"engine:{WOMAN}") == "clear"


def test_an_agent_is_published_only_on_a_voice_that_exists() -> None:
    cfg = AgentConfig(
        tenant_id=str(uuid.uuid4()),
        agent_id=str(uuid.uuid4()),
        name="Meera",
        direction="both",
        system_prompt="Answer questions about the shop.",
        opening_line="Hello.",
        engine_voice_id=WOMAN,
    )
    PipecatEngine()._check(cfg)
    with pytest.raises(ProblemError) as refused:
        PipecatEngine()._check(cfg.model_copy(update={"engine_voice_id": "gnani-v9-lakshmi"}))
    assert refused.value.code == "engine_voice_not_in_catalogue"
