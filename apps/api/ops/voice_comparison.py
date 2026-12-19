"""A blind listening comparison of our Cartesia, Sarvam and Gnani own-key voices (D-946).

Admin only, and no client is touched: no agent, rung, price or client account changes. The
founder hears the same Telugu sentences on up to three voices of two or three providers, rates each
side of a pair without knowing which provider spoke it, and only then sees which was which.

WHERE EACH PROVIDER SPEAKS. On the engines that run on our own keys (`OWN_KEY_ENGINES`) every
provider is ours: a Clear voice is Sarvam's on our Sarvam key, or on our own call loop Gnani's on
our Gnani key, and a Studio voice Cartesia's on our Cartesia key, and the engine speaks a preview of
each through the provider itself (`HostsVoices.preview_own_key_voice`). So a round needs no set-up
beyond the keys.

BLINDING. A trial names its two voices by index into the round's `voices`; the round view the
page renders before the round is finished carries the sentence, the scores and the trial id,
never a voice, a label or a provider. The audio is fetched by trial id and side. What it does
not hide: the providers may answer in different audio formats, so a listener reading the
response headers in developer tools could tell them apart.

COST. Each provider charges our own account per character spoken. Clips are cached by
provider, voice, language and text, and each round counts the characters it sent each provider.
No rupee figure is computed: Cartesia is a plan with an allotment, and no Sarvam voice price is
attested here.

HOW LONG A CLIP TOOK TO MAKE is kept with the round and shown after it. It is the whole clip over
HTTP from this server, so it compares the providers with each other and says nothing of a call,
whose first sound is measured where the loop runs (`voice_worker/measure.py`).
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
import secrets
import time
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import combinations
from statistics import median
from typing import Any, Final, Literal
from uuid import UUID

from sqlalchemy import Text, cast, func, select, update
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared.languages import find_language
from whyb_shared.spoken_style import placed_call_opening, style_for

from apps.api.agents.hosted_voices import STUDIO_VOICE_PROVIDER, list_hosted_voices
from apps.api.billing.plans import IST
from apps.api.core.brand import SPOKEN_PRODUCT
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.core.spreadsheet_safety import disarm_for_csv
from apps.api.engine.catalogue import HostsVoices
from apps.api.engine.own_stack import CLEAR_PROVIDER, GNANI_PROVIDER
from apps.api.ops.models import PlatformVoiceComparisonRound, PlatformVoiceComparisonTrial

log = get_logger(__name__)

Provider = Literal["cartesia", "sarvam", "gnani"]
Side = Literal["a", "b"]
Preference = Literal["a", "b", "none"]

SARVAM_PROVIDER: Final = CLEAR_PROVIDER
CARTESIA_PROVIDER: Final = STUDIO_VOICE_PROVIDER
GNANI: Final = GNANI_PROVIDER

MAX_VOICES_PER_PROVIDER: Final = 3
MAX_SENTENCES: Final = 20
#: The longest line a preview speaks (`engine/own_stack.PREVIEW_TEXT_MAX`).
MAX_SENTENCE_CHARS: Final = 200
#: Pairs in one round: every voice of one provider against every voice of another, on every
#: sentence.
MAX_TRIALS: Final = 120
MAX_ROUNDS_LISTED: Final = 50
#: Stored under the voice-preview prefix, so the store's existing read and lifecycle apply.
_CLIP_NAMESPACE: Final = "voice-comparison"
_PROVIDERS: Final[tuple[Provider, ...]] = ("cartesia", "sarvam", "gnani")
_RANDOM: Final = secrets.SystemRandom()


# --- readiness -----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LabState:
    #: Our Sarvam key is stored, so Clear voices can be spoken.
    sarvam_ready: bool
    #: Our Cartesia key is stored, so Studio voices can be spoken.
    cartesia_ready: bool
    #: Our Gnani key is stored, so Gnani's Clear voices can be.
    gnani_ready: bool


def lab_state() -> LabState:
    settings = get_settings()
    return LabState(
        sarvam_ready=bool((settings.sarvam_voice_api_key or "").strip()),
        cartesia_ready=bool((settings.cartesia_api_key or "").strip()),
        gnani_ready=bool((settings.gnani_api_key or "").strip()),
    )


# --- the two catalogues ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CandidateVoice:
    provider: Provider
    vendor_id: str
    label: str
    language: str | None
    gender: str | None


async def sarvam_voices(session: AsyncSession) -> list[CandidateVoice]:
    return await _clear_voices(session, "sarvam")


async def gnani_voices(session: AsyncSession) -> list[CandidateVoice]:
    return await _clear_voices(session, "gnani")


async def _clear_voices(session: AsyncSession, provider: Provider) -> list[CandidateVoice]:
    """Every Clear voice of `provider` the last sync listed, added or not: a round is how an
    operator hears which to add."""
    rows = await list_hosted_voices(session, scope="all")
    return [
        CandidateVoice(
            provider=provider,
            vendor_id=row.vendor_id,
            label=row.vendor_label,
            language=row.accent,
            gender=row.gender,
        )
        for row in rows
        if row.provider == provider and row.withdrawn_at is None
    ]


async def cartesia_voices(session: AsyncSession) -> list[CandidateVoice]:
    """The Studio (Cartesia) voices an operator added under Voices and the platform still
    lists: the ones Studio would actually sell."""
    rows = await list_hosted_voices(session, scope="added")
    return [
        CandidateVoice(
            provider="cartesia",
            vendor_id=row.vendor_id,
            label=row.vendor_label,
            language=row.accent,
            gender=row.gender,
        )
        for row in rows
        if row.source == "byok" and row.provider == CARTESIA_PROVIDER and row.withdrawn_at is None
    ]


# --- the default sentences ------------------------------------------------------------

#: A quoted phrase in a number rule: what an agent says, in the language's letters.
_QUOTED: Final = re.compile(r"\"([^\"]+)\"")


def default_language() -> str:
    """The language a round is in when the operator names none: the console's
    `default_agent_language`, the language a new agent starts in, so a comparison and
    the agents it informs agree without anyone choosing."""
    return get_settings().default_agent_language


def default_sentences(language: str | None = None) -> list[str]:
    """Lines from our spoken style for `language`, never written here: the two placed-call
    openings, the agent's side of the approved in-call examples, the quoted phrases of each
    number rule joined into one line (on Telugu: prices, big amounts, quantities, times,
    days and digits), and the spelled web address. Each is held to the preview cap."""
    language = language or default_language()
    style = style_for(language)
    if style is None:
        return []
    lines: list[str] = [
        placed_call_opening(language, business=SPOKEN_PRODUCT),
        placed_call_opening(language, business=SPOKEN_PRODUCT, introduced=True),
    ]
    for exchange in style.prompt_examples:
        lines.extend(turn.text for turn in exchange if turn.speaker == "agent")
    for rule in style.number_rules:
        phrases = _QUOTED.findall(rule)
        if phrases:
            lines.append(", ".join(phrases))
    if style.spelled_address:
        lines.append(style.spelled_address)
    seen: set[str] = set()
    out: list[str] = []
    for line in lines:
        line = line.strip()
        if line and line not in seen and len(line) <= MAX_SENTENCE_CHARS:
            seen.add(line)
            out.append(line)
    return out[:MAX_SENTENCES]


# --- rounds ---------------------------------------------------------------------------


def _invalid(code: str, title: str, detail: str) -> ProblemError:
    return ProblemError(kind="validation", code=code, title=title, detail=detail)


def clean_sentences(sentences: list[str]) -> list[str]:
    cleaned: list[str] = []
    for raw in sentences:
        line = " ".join(raw.split())
        if not line:
            continue
        if len(line) > MAX_SENTENCE_CHARS:
            raise _invalid(
                "voice_comparison_sentence_too_long",
                "A sentence is too long",
                f"Each sentence may be at most {MAX_SENTENCE_CHARS} characters, the voice "
                "platform's limit for a preview.",
            )
        if line not in cleaned:
            cleaned.append(line)
    if not cleaned or len(cleaned) > MAX_SENTENCES:
        raise _invalid(
            "voice_comparison_sentences",
            "Choose between 1 and 20 sentences",
            f"A round reads 1 to {MAX_SENTENCES} different sentences.",
        )
    return cleaned


def _pick(
    wanted: list[str], available: list[CandidateVoice], provider: Provider
) -> list[CandidateVoice]:
    if len(wanted) > MAX_VOICES_PER_PROVIDER or len(set(wanted)) != len(wanted):
        raise _invalid(
            "voice_comparison_voice_count",
            f"Choose at most {MAX_VOICES_PER_PROVIDER} voices of each provider",
            f"Pick up to {MAX_VOICES_PER_PROVIDER} different {provider} voices.",
        )
    by_id = {voice.vendor_id: voice for voice in available}
    missing = [voice_id for voice_id in wanted if voice_id not in by_id]
    if missing:
        raise _invalid(
            "voice_comparison_unknown_voice",
            "A chosen voice is not listed",
            f"{len(missing)} chosen {provider} voice(s) are not in the provider's current list.",
        )
    return [by_id[voice_id] for voice_id in wanted]


def plan_trials(
    counts: Sequence[int], sentences: int, *, rng: Any = _RANDOM
) -> list[tuple[int, int, int]]:
    """`(sentence index, voice A, voice B)` for every voice of one provider against every voice of
    another on every sentence, which provider takes side A drawn for each pair, in a shuffled
    order. `counts` is how many voices each provider has, in the order their voices are indexed."""
    owner = [provider for provider, count in enumerate(counts) for _ in range(count)]
    trials: list[tuple[int, int, int]] = []
    for sentence in range(sentences):
        for first, second in combinations(range(len(owner)), 2):
            if owner[first] == owner[second]:
                continue
            a, b = (first, second) if rng.random() < 0.5 else (second, first)
            trials.append((sentence, a, b))
    rng.shuffle(trials)
    return trials


def _language_name(tag: str) -> str:
    row = find_language(tag)
    return row.english_name if row is not None else tag


async def create_round(
    session: AsyncSession,
    *,
    title: str,
    language: str,
    chosen: Mapping[Provider, list[str]],
    sentences: list[str],
    actor_id: UUID,
) -> PlatformVoiceComparisonRound:
    """`chosen` is the voices of each provider, by its ids; a provider left out has none."""
    lines = clean_sentences(sentences)
    counts = [len(chosen.get(provider, ())) for provider in _PROVIDERS]
    if sum(count > 0 for count in counts) < 2:
        raise _invalid(
            "voice_comparison_one_provider",
            "Choose voices of at least two providers",
            "A pair is always two providers' voices reading the same sentence.",
        )
    pairs = sum(a * b for a, b in combinations(counts, 2)) * len(lines)
    if pairs > MAX_TRIALS:
        raise _invalid(
            "voice_comparison_too_many_pairs",
            "This round would be too long to rate",
            f"It would be {pairs} pairs; a round is at most {MAX_TRIALS}. Choose fewer "
            "voices or sentences.",
        )
    listed = {"cartesia": cartesia_voices, "sarvam": sarvam_voices, "gnani": gnani_voices}
    voices = [
        {"provider": v.provider, "vendor_id": v.vendor_id, "label": v.label, "made_ms": []}
        for provider in _PROVIDERS
        if chosen.get(provider)
        for v in _pick(chosen[provider], await listed[provider](session), provider)
    ]
    round_ = PlatformVoiceComparisonRound(
        title=" ".join(title.split()) or f"{_language_name(language)} voices",
        language=language,
        voices=voices,
        sentences=lines,
        created_by=actor_id,
    )
    session.add(round_)
    await session.flush()
    for position, (sentence, a, b) in enumerate(plan_trials(counts, len(lines)), start=1):
        session.add(
            PlatformVoiceComparisonTrial(
                round_id=round_.id,
                position=position,
                sentence_index=sentence,
                voice_a=a,
                voice_b=b,
            )
        )
    await session.flush()
    return round_


async def read_round(session: AsyncSession, round_id: UUID) -> PlatformVoiceComparisonRound:
    found = await session.get(PlatformVoiceComparisonRound, round_id)
    if found is None:
        raise ProblemError.not_found("Comparison round")
    return found


async def round_trials(session: AsyncSession, round_id: UUID) -> list[PlatformVoiceComparisonTrial]:
    return list(
        (
            await session.execute(
                select(PlatformVoiceComparisonTrial)
                .where(PlatformVoiceComparisonTrial.round_id == round_id)
                .order_by(PlatformVoiceComparisonTrial.position)
                .limit(MAX_TRIALS)
            )
        )
        .scalars()
        .all()
    )


async def list_rounds(
    session: AsyncSession, *, limit: int = MAX_ROUNDS_LISTED
) -> list[tuple[PlatformVoiceComparisonRound, int, int]]:
    """The latest rounds, each with its pairs and pairs rated."""
    trials = PlatformVoiceComparisonTrial
    rated = func.count(trials.rated_at)
    rows = (
        await session.execute(
            select(PlatformVoiceComparisonRound, func.count(trials.id), rated)
            .join(trials, trials.round_id == PlatformVoiceComparisonRound.id)
            .group_by(PlatformVoiceComparisonRound.id)
            .order_by(PlatformVoiceComparisonRound.created_at.desc())
            .limit(min(limit, MAX_ROUNDS_LISTED))
        )
    ).all()
    return [(row[0], int(row[1]), int(row[2])) for row in rows]


def _finished_already() -> ProblemError:
    return ProblemError.conflict(
        "voice_comparison_finished",
        "This round is finished, so its ratings are final.",
        remediation="Start a new round to listen again.",
    )


async def _trial(
    session: AsyncSession, trial_id: UUID
) -> tuple[PlatformVoiceComparisonTrial, PlatformVoiceComparisonRound]:
    trial = await session.get(PlatformVoiceComparisonTrial, trial_id)
    if trial is None:
        raise ProblemError.not_found("Comparison pair")
    return trial, await read_round(session, trial.round_id)


async def _lock_round(session: AsyncSession, round_id: UUID) -> PlatformVoiceComparisonRound:
    """The round row under FOR UPDATE, so a rating and a finish on the same round take turns:
    without it a rating read before the finish commits could land after the reveal."""
    found = (
        await session.execute(
            select(PlatformVoiceComparisonRound)
            .where(PlatformVoiceComparisonRound.id == round_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if found is None:
        raise ProblemError.not_found("Comparison round")
    return found


async def rate_trial(
    session: AsyncSession,
    trial_id: UUID,
    *,
    rating_a: int,
    rating_b: int,
    preference: Preference,
    actor_id: UUID,
) -> PlatformVoiceComparisonTrial:
    trial, round_ = await _trial(session, trial_id)
    round_ = await _lock_round(session, round_.id)
    if round_.finished_at is not None:
        raise _finished_already()
    trial.rating_a, trial.rating_b, trial.preference = rating_a, rating_b, preference
    trial.rated_by, trial.rated_at = actor_id, datetime.now(UTC)
    await session.flush()
    return trial


async def finish_round(session: AsyncSession, round_id: UUID) -> PlatformVoiceComparisonRound:
    """Close the round so its providers can be shown. Every pair must be rated first; a
    round already finished stays as it was."""
    round_ = await _lock_round(session, round_id)
    if round_.finished_at is not None:
        return round_
    left = sum(1 for t in await round_trials(session, round_id) if t.rated_at is None)
    if left:
        raise ProblemError.conflict(
            "voice_comparison_unrated",
            f"{left} pair(s) are not rated yet.",
            remediation="Rate every pair, then finish the round.",
        )
    # CAS on `finished_at`, so two finishes cannot both stamp it.
    await session.execute(
        update(PlatformVoiceComparisonRound)
        .where(
            PlatformVoiceComparisonRound.id == round_id,
            PlatformVoiceComparisonRound.finished_at.is_(None),
        )
        .values(finished_at=func.now())
    )
    await session.refresh(round_)
    return round_


def require_finished(round_: PlatformVoiceComparisonRound) -> datetime:
    """When the round was finished; refused while it is not, so nothing reveals early."""
    if round_.finished_at is None:
        raise ProblemError.conflict(
            "voice_comparison_not_finished",
            "Which provider spoke each voice is shown only once the round is finished.",
            remediation="Rate every pair and finish the round first.",
        )
    return round_.finished_at


# --- audio ----------------------------------------------------------------------------


def clip_identity(provider: str, vendor_id: str, language: str, text: str) -> str:
    """What a cached clip is: the same provider, voice, language and words always sound the
    same, so a second round re-uses the clip and the provider is not paid twice."""
    digest = hashlib.sha256(text.encode()).hexdigest()
    return f"{_CLIP_NAMESPACE}:{provider}:{vendor_id}:{language}:{digest}"


@dataclass(frozen=True, slots=True)
class Clip:
    data: bytes
    content_type: str


async def trial_audio(
    session: AsyncSession, engine: HostsVoices, trial_id: UUID, side: Side
) -> Clip:
    """One side of one pair, from the cache or spoken now and cached."""
    from apps.api.ops.hosted_voice_routes import sniff_preview_type
    from apps.workers.storage import read_voice_preview, store_voice_preview, voice_preview_key

    trial, round_ = await _trial(session, trial_id)
    index = trial.voice_a if side == "a" else trial.voice_b
    voice = round_.voices[index]
    provider = str(voice["provider"])
    vendor_id = str(voice["vendor_id"])
    text = str(round_.sentences[trial.sentence_index])
    key = voice_preview_key(clip_identity(provider, vendor_id, round_.language, text))
    cached = await read_voice_preview(key)
    if cached is not None and (kind := sniff_preview_type(cached)) is not None:
        return Clip(data=cached, content_type=kind)
    began = time.monotonic()
    audio = await engine.preview_own_key_voice(
        voice_id=vendor_id, text=text, language=round_.language
    )
    took_ms = round((time.monotonic() - began) * 1000)
    kind = sniff_preview_type(audio.data)
    if kind is None:
        raise ProblemError(
            kind="business_rule",
            code="voice_comparison_audio_unplayable",
            title="The voice platform's audio cannot be played",
            detail="The clip it returned is not MP3 or WAV audio.",
            remediation="Try the pair again.",
        )
    await store_voice_preview(key=key, data=audio.data, content_type=kind)
    rounds = PlatformVoiceComparisonRound
    column = {
        SARVAM_PROVIDER: rounds.sarvam_chars,
        CARTESIA_PROVIDER: rounds.cartesia_chars,
        GNANI: rounds.gnani_chars,
    }[provider]
    # One statement, so two clips spoken at once both count. A round from before the times were
    # kept has no list to add to, and stays without.
    await session.execute(
        update(rounds)
        .where(rounds.id == round_.id)
        .values(
            {
                column: column + len(text),
                rounds.voices: func.jsonb_insert(
                    rounds.voices,
                    cast([str(index), "made_ms", "-1"], ARRAY(Text)),
                    cast(took_ms, JSONB),
                    True,
                ),
            }
        )
    )
    log.info(
        "voice_comparison_clip_spoken",
        extra={"round_id": str(round_.id), "provider": provider, "chars": len(text)},
    )
    return Clip(data=audio.data, content_type=kind)


# --- the reveal -----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class VoiceResult:
    provider: Provider
    vendor_id: str
    label: str
    heard: int
    mean_naturalness: float | None
    preferred: int
    not_preferred: int
    no_preference: int
    #: The middle time its clips took to make; None when every one was made for an earlier round.
    made_ms: int | None


@dataclass(frozen=True, slots=True)
class ProviderResult:
    provider: Provider
    voices: int
    heard: int
    mean_naturalness: float | None
    preferred: int
    #: Share of all pairs where this provider's side was preferred, 0-1.
    preferred_share: float | None
    characters: int


@dataclass(frozen=True, slots=True)
class RoundSummary:
    pairs: int
    no_preference: int
    voices: list[VoiceResult]
    providers: list[ProviderResult]


def _mean(scores: list[int]) -> float | None:
    return round(sum(scores) / len(scores), 2) if scores else None


def summarise(
    round_: PlatformVoiceComparisonRound, trials: list[PlatformVoiceComparisonTrial]
) -> RoundSummary:
    voices = round_.voices
    scores: dict[int, list[int]] = defaultdict(list)
    tally: dict[int, dict[str, int]] = defaultdict(lambda: {"won": 0, "lost": 0, "tie": 0})
    ties = 0
    for t in trials:
        if t.rated_at is None or t.rating_a is None or t.rating_b is None:
            continue
        scores[t.voice_a].append(t.rating_a)
        scores[t.voice_b].append(t.rating_b)
        if t.preference == "none":
            ties += 1
            tally[t.voice_a]["tie"] += 1
            tally[t.voice_b]["tie"] += 1
        else:
            winner, loser = (
                (t.voice_a, t.voice_b) if t.preference == "a" else (t.voice_b, t.voice_a)
            )
            tally[winner]["won"] += 1
            tally[loser]["lost"] += 1
    per_voice = [
        VoiceResult(
            provider=voice["provider"],
            vendor_id=str(voice["vendor_id"]),
            label=str(voice["label"]),
            heard=len(scores[i]),
            mean_naturalness=_mean(scores[i]),
            preferred=tally[i]["won"],
            not_preferred=tally[i]["lost"],
            no_preference=tally[i]["tie"],
            made_ms=round(median(voice["made_ms"])) if voice.get("made_ms") else None,
        )
        for i, voice in enumerate(voices)
    ]
    rated = sum(1 for t in trials if t.rated_at is not None)
    chars = {
        "cartesia": round_.cartesia_chars,
        "sarvam": round_.sarvam_chars,
        "gnani": round_.gnani_chars,
    }
    providers: list[ProviderResult] = []
    for provider in _PROVIDERS:
        mine = [i for i, voice in enumerate(voices) if voice["provider"] == provider]
        if not mine:
            continue
        won = sum(tally[i]["won"] for i in mine)
        providers.append(
            ProviderResult(
                provider=provider,
                voices=len(mine),
                heard=sum(len(scores[i]) for i in mine),
                mean_naturalness=_mean([s for i in mine for s in scores[i]]),
                preferred=won,
                preferred_share=round(won / rated, 3) if rated else None,
                characters=chars[provider],
            )
        )
    return RoundSummary(pairs=rated, no_preference=ties, voices=per_voice, providers=providers)


CSV_COLUMNS: Final = (
    "pair",
    "sentence",
    "voice_a_provider",
    "voice_a_label",
    "voice_a_id",
    "naturalness_a",
    "voice_b_provider",
    "voice_b_label",
    "voice_b_id",
    "naturalness_b",
    "preference",
    "preferred_provider",
    "rated_at_ist",
    "rated_by",
)


def export_csv(
    round_: PlatformVoiceComparisonRound, trials: list[PlatformVoiceComparisonTrial]
) -> str:
    """Every pair with both voices named, after the round is finished. Each cell is disarmed
    for a spreadsheet, since a sentence is typed by an operator."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(CSV_COLUMNS)
    voices = round_.voices
    for t in trials:
        a, b = voices[t.voice_a], voices[t.voice_b]
        preferred = {"a": a["provider"], "b": b["provider"]}.get(t.preference or "", "")
        row = (
            t.position,
            round_.sentences[t.sentence_index],
            a["provider"],
            a["label"],
            a["vendor_id"],
            t.rating_a if t.rating_a is not None else "",
            b["provider"],
            b["label"],
            b["vendor_id"],
            t.rating_b if t.rating_b is not None else "",
            t.preference or "",
            preferred,
            t.rated_at.astimezone(IST).isoformat(timespec="seconds") if t.rated_at else "",
            str(t.rated_by) if t.rated_by else "",
        )
        writer.writerow([disarm_for_csv(str(cell)) for cell in row])
    return out.getvalue()


__all__ = [
    "CARTESIA_PROVIDER",
    "CSV_COLUMNS",
    "GNANI",
    "MAX_ROUNDS_LISTED",
    "MAX_SENTENCES",
    "MAX_SENTENCE_CHARS",
    "MAX_TRIALS",
    "MAX_VOICES_PER_PROVIDER",
    "SARVAM_PROVIDER",
    "CandidateVoice",
    "Clip",
    "LabState",
    "ProviderResult",
    "RoundSummary",
    "VoiceResult",
    "cartesia_voices",
    "clean_sentences",
    "clip_identity",
    "create_round",
    "default_language",
    "default_sentences",
    "export_csv",
    "finish_round",
    "gnani_voices",
    "lab_state",
    "list_rounds",
    "plan_trials",
    "rate_trial",
    "read_round",
    "require_finished",
    "round_trials",
    "sarvam_voices",
    "summarise",
    "trial_audio",
]
