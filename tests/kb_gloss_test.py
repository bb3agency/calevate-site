"""The English gloss: the script rule, the sweep's idempotency, and its spend controls.

The retrieval half — does the gloss actually make a Tenglish question find anything — is
`tests/kb_gloss_retrieval_test.py`, and the tenancy half is `tests/kb_gloss_rls_test.py`.
This file is about the WRITE side: which chunks earn a gloss, what a re-run costs, and
whether a call we paid for reached the ledger.

NO NETWORK. `chat.complete` is substituted, because what is under test is the sweep's
decisions — claim, classify, store, meter — and none of them is a fact about Azure. The
substitute COUNTS ITS CALLS, which is how "re-running the worker does not re-pay" is
asserted as a number rather than as an absence of new rows.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import pytest
from apps.api.db.session import tenant_session
from apps.api.kb import service as kb_service
from apps.api.kb.gloss import (
    GLOSS_NOT_NEEDED,
    GLOSS_PENDING,
    GLOSS_READY,
    GLOSS_STATES,
    GLOSSED_SCRIPTS,
    SCRIPT_LATIN,
    SCRIPT_TELUGU,
    dominant_script,
    gloss_applies,
    gloss_key,
    needs_gloss,
)
from apps.workers import kb_gloss
from sqlalchemy import text
from tests.conftest import turn_pip_on_for_tests
from tests.kb_workflow_test import _tenant_with_published_agent

#: One Telugu-script fact and one English fact, both real sentences a clinic would write.
#: The Telugu one carries a Latin borrowing ("WhatsApp") on purpose: a script test that
#: flipped to `latin` the moment a client named a brand would mark most real Telugu
#: knowledge `not_needed` and quietly ship none of this feature.
TELUGU_BODY = (
    "సన్‌రైజ్ క్లినిక్ ఆదివారం ఉదయం 9 గంటల నుండి మధ్యాహ్నం 12 గంటల వరకు మాత్రమే పని చేస్తుంది. "
    "రిపోర్టులు అదే రోజు సాయంత్రం వాట్సాప్‌లో పంపుతారు, WhatsApp నంబర్ ఒకటే."
)
ENGLISH_BODY = "The consultation fee for a first visit is 500 rupees, payable at reception."
#: A Hindi and a Tamil passage, written as escapes: the letters live in json data files only.
DEVANAGARI_BODY = (
    "\u0926\u0941\u0915\u093e\u0928 \u0938\u0941\u092c\u0939 9 "
    "\u092c\u091c\u0947 \u0916\u0941\u0932\u0924\u0940 \u0939\u0948\u0964"
)
TAMIL_BODY = (
    "\u0b95\u0b9f\u0bc8 \u0b95\u0bbe\u0bb2\u0bc8 "
    "9 \u0bae\u0ba3\u0bbf\u0b95\u0bcd\u0b95\u0bc1 "
    "\u0ba4\u0bbf\u0bb1\u0b95\u0bcd\u0b95\u0bc1\u0bae\u0bcd."
)


@dataclass
class _FakeUsage:
    prompt_tokens: int = 120
    output_tokens: int = 40
    cached_tokens_in: int | None = None


@dataclass
class _FakeOutcome:
    content: str | None
    finish_reason: str = "stop"
    usage: _FakeUsage | None = None


class _RecordingProvider:
    """A stand-in for `chat.complete` that records WHICH TEXT it was asked to translate.

    Recording the text rather than only a count, because the sweep is fleet-wide: another
    test's tenant left in the database would move a bare call counter and make an
    idempotency assertion fail for a reason that has nothing to do with idempotency. "This
    body was sent exactly once" is the property, and it is true regardless of who else is
    in the worklist.
    """

    def __init__(self, reply: str = "The clinic is open on Sunday from 9 am to 12 noon.") -> None:
        self.seen: list[str] = []
        self.reply = reply

    async def __call__(self, _leg: Any, messages: Any, **_kwargs: Any) -> _FakeOutcome:
        self.seen.append(str(messages[-1]["content"]))
        return _FakeOutcome(content=self.reply, usage=_FakeUsage())


def _unique(body: str) -> str:
    """The same body, made unique to this test run by a run of DIGITS.

    THE SWEEP IS FLEET-WIDE, which makes "this text was sent to the provider exactly once"
    a claim about the whole database rather than about one tenant — and a chunk another
    test left `pending` (the empty-completion case does, deliberately) would be swept up by
    the next test's tick and counted against it. That failure looks exactly like an
    idempotency defect and is not one.

    DIGITS rather than a uuid's hex, and that is the load-bearing detail: `dominant_script`
    counts Telugu letters against LATIN letters and ignores everything else, so appending
    `a3f9` to a Telugu body nudges it toward `latin` while appending `4179` cannot move it
    at all. A fixture that changed the property under test would be worse than the flake.
    """
    return f"{body} {uuid.uuid4().int % 10**12:012d}"


async def _tenant_with_pending_chunks(
    *bodies: str, pip_on: bool = True
) -> tuple[uuid.UUID, uuid.UUID, list[str]]:
    """A tenant whose agent has one submitted source per body, awaiting review.

    Submitted through `kb.service.submit_source` and never inserted: what makes a chunk
    exist is the ingestion path, and a fixture that wrote `kb_documents` directly would
    prove the sweep works on rows no client could produce. Returns the bodies AS STORED,
    because `_unique` made them different from what the caller passed.
    """
    tenant_id, agent_id = await _tenant_with_published_agent()
    stored = [_unique(body) for body in bodies]
    async with tenant_session(tenant_id) as session:
        for i, body in enumerate(stored):
            await kb_service.submit_source(
                session,
                tenant_id=tenant_id,
                name=f"Source {i}",
                body=body,
            )
    if pip_on:
        await turn_pip_on_for_tests(uuid.UUID(str(tenant_id)))
    return uuid.UUID(str(tenant_id)), uuid.UUID(str(agent_id)), stored


async def _states(tenant_id: uuid.UUID) -> list[tuple[str, str | None, str | None]]:
    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT d.gloss_state, d.gloss, d.gloss_model FROM kb_documents d "
                    "JOIN kb_sources s ON s.id = d.source_id ORDER BY s.name, d.idx"
                )
            )
        ).all()
    return [(str(r[0]), r[1], r[2]) for r in rows]


async def _run_sweep(
    monkeypatch: pytest.MonkeyPatch,
    provider: _RecordingProvider,
    *,
    only: uuid.UUID | None = None,
) -> str:
    """One tick, with the provider substituted and the tenant list narrowed.

    `only` NARROWS THE WORKLIST, and it is isolation rather than a shortcut. The sweep is
    fleet-wide with a per-tick ceiling, so a suite that has left pending chunks behind
    elsewhere would spend `MAX_CHUNKS_PER_TICK` before ever reaching the tenant under test —
    and the resulting "my chunk was not glossed" reads exactly like a defect in the code
    under test. The real worklist query is asserted separately, on its own, below.
    """
    monkeypatch.setattr(kb_gloss.chat, "complete", provider)
    monkeypatch.setattr(kb_gloss, "azure_credentials", lambda: ("res", "key", "deployment-abc"))
    if only is not None:
        # The account under test has Pip on: a gloss is bought only for one that does.
        await turn_pip_on_for_tests(only)

        async def _one() -> list[uuid.UUID]:
            return [only]

        monkeypatch.setattr(kb_gloss, "tenants_holding_knowledge", _one)
    return await kb_gloss.write_knowledge_glosses({"job_try": 1})


# --- the script rule ---------------------------------------------------------------


def test_the_script_of_a_string_is_decided_by_its_letters_not_by_a_language_guess() -> None:
    """Telugu with English borrowings is still Telugu; romanised Telugu is not.

    THE SECOND HALF IS THE WHOLE PRODUCT PROBLEM. "Sunday roju clinic enni gantalu" is a
    Telugu sentence and this function must call it Latin, because that is the string
    Saaras hands us and Latin is the script it cannot match a Telugu passage with.
    """
    assert dominant_script(TELUGU_BODY) == SCRIPT_TELUGU == "Telu"
    assert dominant_script(ENGLISH_BODY) == SCRIPT_LATIN == "Latn"
    assert dominant_script("Sunday roju clinic enni gantala varaku open untundi?") == "Latn"
    assert dominant_script(DEVANAGARI_BODY) == "Deva"
    # Nothing that carries script at all: neither, and therefore left alone.
    assert dominant_script("8000 // 500 :: 9") == "other"
    assert dominant_script("") == "other"


def test_a_chunk_in_any_script_an_agent_speaks_earns_a_gloss() -> None:
    """Telugu is not the only language a business writes its knowledge in: a Hindi passage
    is missed by a romanised Hindi question exactly as a Telugu one is."""
    assert needs_gloss(TELUGU_BODY) is True
    assert needs_gloss(DEVANAGARI_BODY) is True
    assert needs_gloss(TAMIL_BODY) is True
    assert needs_gloss(ENGLISH_BODY) is False
    assert needs_gloss("Sunday roju clinic open untundi") is False
    assert needs_gloss("8000") is False


def test_the_gate_opens_only_across_scripts() -> None:
    """The property that makes same-script retrieval structurally unperturbable."""
    # The case the feature exists for: Latin question, Telugu passage.
    assert gloss_applies(question="Sunday roju clinic open aa?", passage=TELUGU_BODY) is True
    assert gloss_applies(question="Is the clinic open on Sunday?", passage=TELUGU_BODY) is True
    # Same script, both directions: shut, so the score cannot move.
    assert gloss_applies(question="ఆదివారం తెరిచి ఉందా?", passage=TELUGU_BODY) is False
    assert gloss_applies(question="What is the fee?", passage=ENGLISH_BODY) is False
    # A question with no script of its own does not open the arm on every passage at once.
    assert gloss_applies(question="8000?", passage=TELUGU_BODY) is False
    # Romanised Hindi against a Devanagari passage is the same case as Tenglish.
    assert gloss_applies(question="dukaan kab khulti hai?", passage=DEVANAGARI_BODY) is True


def test_every_script_an_agent_speaks_is_glossed() -> None:
    """Derived from the built languages, so staging a language glosses its script."""
    from calevate_shared.languages import built_languages

    spoken = {row.script.iso15924 for row in built_languages()} - {SCRIPT_LATIN}
    assert spoken == set(GLOSSED_SCRIPTS)
    assert {"Telu", "Deva"} <= GLOSSED_SCRIPTS


def test_the_states_the_column_accepts_are_the_states_the_module_names() -> None:
    """`GLOSS_STATES` is rendered into the CHECK by migration `a7f4c31d95e8`, so the two
    can only disagree by somebody editing one of them alone."""
    assert set(GLOSS_STATES) == {GLOSS_PENDING, GLOSS_READY, GLOSS_NOT_NEEDED}


# --- the sweep ---------------------------------------------------------------------


async def test_a_telugu_chunk_is_glossed_and_an_english_chunk_costs_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both directions of the per-chunk decision, and the English one pays no provider.

    That asymmetry is the feature's cost model: an English-speaking account's knowledge
    base is closed out for free by a character count, and only Telugu text reaches Azure.
    """
    tenant_id, _, (telugu, english) = await _tenant_with_pending_chunks(TELUGU_BODY, ENGLISH_BODY)
    provider = _RecordingProvider()
    await _run_sweep(monkeypatch, provider, only=tenant_id)

    states = await _states(tenant_id)
    assert len(states) == 2
    telugu_row = next(s for s in states if s[0] == GLOSS_READY)
    english_row = next(s for s in states if s[0] == GLOSS_NOT_NEEDED)
    # The model's English, plus the run of digits `_unique` added to the body that the
    # stub's English leaves out (`gloss_key` restores every dropped number).
    assert telugu_row[1] == gloss_key(telugu, provider.reply, max_chars=kb_gloss.MAX_GLOSS_CHARS)
    assert telugu_row[1].startswith(provider.reply) and telugu_row[1] != provider.reply
    # The MODEL, not the deployment: `rates.llm_inr_per_ktok` publishes no price for a
    # deployment name, and this column is what a reviewer's screen labels the gloss with.
    assert telugu_row[2] and telugu_row[2] != "deployment-abc"
    assert english_row[1] is None and english_row[2] is None
    assert provider.seen.count(telugu) == 1
    assert english not in provider.seen, "an English chunk reached the provider"


async def test_knowledge_is_not_glossed_until_the_owner_turns_pip_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FAILS IF: a client's knowledge reaches a language-model provider before the account's
    owner turned Pip on (the published sub-processor promise). The chunk stays `pending`
    and is glossed by the first tick after consent."""
    tenant_id, _, (telugu,) = await _tenant_with_pending_chunks(TELUGU_BODY, pip_on=False)
    provider = _RecordingProvider()
    monkeypatch.setattr(kb_gloss.chat, "complete", provider)
    monkeypatch.setattr(kb_gloss, "azure_credentials", lambda: ("res", "key", "deployment-abc"))

    async def _one() -> list[uuid.UUID]:
        return [tenant_id]

    monkeypatch.setattr(kb_gloss, "tenants_holding_knowledge", _one)
    await kb_gloss.write_knowledge_glosses({"job_try": 1})

    assert provider.seen == []
    assert [s[0] for s in await _states(tenant_id)] == [GLOSS_PENDING]

    await turn_pip_on_for_tests(tenant_id)
    await kb_gloss.write_knowledge_glosses({"job_try": 1})
    assert provider.seen == [telugu]
    assert [s[0] for s in await _states(tenant_id)] == [GLOSS_READY]


async def test_a_tripped_platform_brake_buys_no_gloss(monkeypatch: pytest.MonkeyPatch) -> None:
    """FAILS IF: the sweep keeps spending on our key after the platform AI brake paused
    dashboard AI for every account. The chunk stays `pending` for the tick after."""
    tenant_id, _, _ = await _tenant_with_pending_chunks(TELUGU_BODY)
    provider = _RecordingProvider()

    async def _tripped(_session: Any, **_kw: Any) -> bool:
        return True

    monkeypatch.setattr(kb_gloss, "platform_brake_tripped", _tripped)
    await _run_sweep(monkeypatch, provider, only=tenant_id)

    assert provider.seen == []
    assert [s[0] for s in await _states(tenant_id)] == [GLOSS_PENDING]


async def test_re_running_the_sweep_neither_duplicates_nor_re_pays(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """IDEMPOTENCY, asserted as a call count rather than as an absence of new rows.

    A second tick must find nothing to do. `gloss_state` is what makes that true for the
    ENGLISH chunk as well — `gloss IS NULL` would re-select it forever and re-pay a model
    call to reach the same "no", which is the defect the column exists to prevent.
    """
    tenant_id, _, (telugu, english) = await _tenant_with_pending_chunks(TELUGU_BODY, ENGLISH_BODY)
    provider = _RecordingProvider()
    await _run_sweep(monkeypatch, provider, only=tenant_id)
    first = await _states(tenant_id)
    assert provider.seen.count(telugu) == 1

    await _run_sweep(monkeypatch, provider, only=tenant_id)
    assert provider.seen.count(telugu) == 1, (
        "a second tick re-paid for a chunk it had already glossed"
    )
    assert english not in provider.seen, (
        "a second tick re-paid to rediscover that an English chunk needs nothing"
    )
    assert await _states(tenant_id) == first


async def test_a_paid_gloss_reaches_the_ledger_under_its_own_feature_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Hard rule 7, and the SEPARABILITY the feature name buys.

    This is background spend no client action triggers, so an operator asking "what did we
    spend on the client's behalf" must be able to isolate it — which is only possible if
    the rows say `kb_gloss` and not the name of an interactive surface.
    """
    tenant_id, _, _bodies = await _tenant_with_pending_chunks(TELUGU_BODY, ENGLISH_BODY)
    await _run_sweep(monkeypatch, _RecordingProvider(), only=tenant_id)

    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT unit_type, qty, meta ->> 'feature' FROM usage_events "
                    "WHERE meta ->> 'feature' = 'kb_gloss'"
                )
            )
        ).all()
    assert rows, "a translation we paid for did not reach usage_events"
    assert {str(r[2]) for r in rows} == {"kb_gloss"}
    # Two rows, in and out, and a positive quantity on each: the shape
    # `record_ai_assist_usage` writes. Nothing here is estimated — the fake provider
    # returned a usage block, which is the only case that may be metered at all.
    assert all(float(r[1]) > 0 for r in rows)


async def test_a_later_gloss_failing_does_not_unrecord_a_gloss_already_paid_for(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Hard rule 7 per CHUNK, which is the unit the provider charges for.

    A tenant's chunks used to share one transaction, so a transport failure translating the
    second rolled back the first chunk's gloss, its state AND its `usage_events` rows after
    it had been paid for: the spend was off the books and the next tick paid again.
    """
    import httpx

    tenant_id, _, _bodies = await _tenant_with_pending_chunks(TELUGU_BODY, TELUGU_BODY)
    succeed = _RecordingProvider()

    async def _second_fails(leg: Any, messages: Any, **kwargs: Any) -> _FakeOutcome:
        if succeed.seen:
            raise httpx.ConnectError("provider unavailable")
        return await succeed(leg, messages, **kwargs)

    monkeypatch.setattr(kb_gloss.chat, "complete", _second_fails)
    monkeypatch.setattr(kb_gloss, "azure_credentials", lambda: ("res", "key", "deployment-abc"))

    async def _one() -> list[uuid.UUID]:
        return [tenant_id]

    monkeypatch.setattr(kb_gloss, "tenants_holding_knowledge", _one)
    await kb_gloss.write_knowledge_glosses({"job_try": 1})

    assert sorted(s[0] for s in await _states(tenant_id)) == [GLOSS_PENDING, GLOSS_READY]
    async with tenant_session(tenant_id) as session:
        metered = (
            await session.execute(
                text("SELECT count(*) FROM usage_events WHERE meta ->> 'feature' = 'kb_gloss'")
            )
        ).scalar_one()
    assert int(metered) > 0, "the gloss that was paid for is on the ledger"
    # Close the refused chunk: the sweep is fleet-wide, and a chunk left `pending` here
    # would be translated by the next test's tick.
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE kb_documents SET gloss_state = :s WHERE gloss_state = :p"),
            {"s": GLOSS_NOT_NEEDED, "p": GLOSS_PENDING},
        )


async def test_an_empty_completion_is_left_pending_rather_than_stored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A provider that answers with nothing must not close the chunk out.

    Storing an empty gloss would mark the chunk `ready` and make the failure permanent and
    invisible; `not_needed` would be a lie about a Telugu chunk. Pending is the honest
    state and the next tick is the retry.
    """
    tenant_id, _, _bodies = await _tenant_with_pending_chunks(TELUGU_BODY)
    await _run_sweep(monkeypatch, _RecordingProvider(reply="   "), only=tenant_id)
    assert [s[0] for s in await _states(tenant_id)] == [GLOSS_PENDING]


async def test_the_real_worklist_query_finds_a_tenant_that_has_uploaded_knowledge() -> None:
    """THE SEAM THE OTHER TESTS NARROW, exercised for real exactly once.

    `_run_sweep(only=...)` substitutes this function, which would let the actual query rot
    unnoticed — an unregistered reason, a renamed column, a trigger that stopped firing —
    while every other test in this file stayed green. D-368's trigger on `kb_sources` is
    what puts the row there, so this asserts the trigger and the query together.
    """
    tenant_id, _, _bodies = await _tenant_with_pending_chunks(TELUGU_BODY)
    assert tenant_id in await kb_gloss.tenants_holding_knowledge()


async def test_a_deployment_with_no_language_credential_runs_without_glossing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Tolerant boot (BACKEND-PATTERNS §2): no credential is a configuration state, not a
    crash and not an alert — every other queue still runs."""
    monkeypatch.setattr(kb_gloss, "azure_credentials", lambda: None)
    assert await kb_gloss.write_knowledge_glosses({"job_try": 1}) == "no_provider"


async def test_no_client_prose_reaches_a_log_line(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Hard rule 6. The sweep handles nothing BUT client prose, so this is the file where
    a stray `extra={"content": ...}` would be cheapest to write and worst to ship."""
    tenant_id, _, _bodies = await _tenant_with_pending_chunks(TELUGU_BODY, ENGLISH_BODY)
    with caplog.at_level("DEBUG"):
        await _run_sweep(monkeypatch, _RecordingProvider(), only=tenant_id)
    emitted = "\n".join(
        [record.getMessage() for record in caplog.records]
        + [str(getattr(record, "__dict__", {})) for record in caplog.records]
    )
    assert TELUGU_BODY[:40] not in emitted
    assert ENGLISH_BODY[:40] not in emitted
    assert "The clinic is open on Sunday" not in emitted
    assert str(tenant_id) in emitted, "the log must still be actionable — ids, just not prose"


# --- the tick with a neighbour in it -----------------------------------------------


async def test_one_tick_over_two_tenants_glosses_and_bills_each_on_its_own_side(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Hard rule 1 AND hard rule 7 on the sweep's own loop, which nothing else measures.

    `_CLAIM_SQL` carries NO tenant predicate — it selects `gloss_state = 'pending'` across
    the whole table and is bounded only by the `tenant_session(tenant_id)` it runs inside.
    That is the right design (RLS is the wall, hard rule 1), and it is also the design
    where one wrong variable is catastrophic and silent: a loop that opened tenant A's
    session and then handed tenant B's id to `_gloss_one` would translate A's knowledge and
    write the `usage_events` row against B — and every other test in this file would stay
    green forever, because each narrows the worklist to ONE tenant with `only=`, and with
    one tenant in the list the two ids are the same value.

    So this is the tick WITH A NEIGHBOUR IN IT. Both tenants are in the worklist, both hold
    one pending Telugu chunk, and the two assertions are the ones only a neighbour makes
    possible:

    * each tenant's chunk is glossed with ITS OWN text — the substitute replies with a
      per-call marker, so a gloss landing on the wrong row is visible as a VALUE rather
      than as a count that happens to add up;
    * each tenant's `usage_events` carries exactly its own charge, read from that tenant's
      own session, which is where a misfiled row is MISSING rather than merely duplicated.
    """
    tenant_a, _, _bodies_a = await _tenant_with_pending_chunks(TELUGU_BODY)
    tenant_b, _, _bodies_b = await _tenant_with_pending_chunks(TELUGU_BODY)

    class _PerCallReply(_RecordingProvider):
        """A distinct reply per request, in claim order, so a gloss traces to its call."""

        async def __call__(self, _leg: Any, messages: Any, **_kwargs: Any) -> _FakeOutcome:
            self.seen.append(str(messages[-1]["content"]))
            return _FakeOutcome(content=f"gloss number {len(self.seen)}", usage=_FakeUsage())

    monkeypatch.setattr(kb_gloss.chat, "complete", _PerCallReply())
    monkeypatch.setattr(kb_gloss, "azure_credentials", lambda: ("res", "key", "deployment-abc"))

    async def _both() -> list[uuid.UUID]:
        return [tenant_a, tenant_b]

    monkeypatch.setattr(kb_gloss, "tenants_holding_knowledge", _both)
    await kb_gloss.write_knowledge_glosses({"job_try": 1})

    glossed = {}
    for tenant_id in (tenant_a, tenant_b):
        states = await _states(tenant_id)
        assert [state[0] for state in states] == [GLOSS_READY], (
            f"tenant {tenant_id} did not end the tick with exactly its own chunk glossed"
        )
        glossed[tenant_id] = states[0][1]
    assert glossed[tenant_a] != glossed[tenant_b], (
        "both tenants' chunks carry the same gloss, so one session wrote the other's row"
    )

    # And the money. One paid call per tenant is two ledger rows (tokens in, tokens out),
    # and they belong to the tenant whose knowledge was translated.
    for tenant_id in (tenant_a, tenant_b):
        async with tenant_session(tenant_id) as session:
            billed = (
                await session.execute(
                    text("SELECT count(*) FROM usage_events WHERE meta ->> 'feature' = 'kb_gloss'")
                )
            ).scalar_one()
        assert billed == 2, (
            f"tenant {tenant_id} was billed {billed} row(s) for one translation — either a "
            "neighbour's spend reached this account's ceiling, or this account's did not"
        )


async def test_a_chunk_the_provider_refuses_is_set_aside_and_the_rest_are_glossed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A provider 400 on one chunk is a verdict on that chunk, not a reason to stop.

    The claim is oldest-first, so a refused chunk left `pending` heads every tick; the loop
    used to stop on it, and the tenant's other chunks were never glossed. One chunk per
    tick here, so the refused chunk is the whole claim unless it is set aside.
    """
    import httpx

    poison = "తిరస్కరణ"
    tenant_id, _, _bodies = await _tenant_with_pending_chunks(
        f"{TELUGU_BODY} {poison}", TELUGU_BODY
    )
    succeed = _RecordingProvider()

    async def _refuses_one(leg: Any, messages: Any, **kwargs: Any) -> _FakeOutcome:
        if poison in str(messages[-1]["content"]):
            request = httpx.Request("POST", "https://provider.test/chat/completions")
            raise httpx.HTTPStatusError(
                "refused", request=request, response=httpx.Response(400, request=request)
            )
        return await succeed(leg, messages, **kwargs)

    monkeypatch.setattr(kb_gloss, "MAX_CHUNKS_PER_TENANT", 1)
    monkeypatch.setattr(kb_gloss.chat, "complete", _refuses_one)
    monkeypatch.setattr(kb_gloss, "azure_credentials", lambda: ("res", "key", "deployment-abc"))

    async def _one() -> list[uuid.UUID]:
        return [tenant_id]

    monkeypatch.setattr(kb_gloss, "tenants_holding_knowledge", _one)
    await kb_gloss.write_knowledge_glosses({"job_try": 1})
    await kb_gloss.write_knowledge_glosses({"job_try": 1})

    assert sorted(s[0] for s in await _states(tenant_id)) == [GLOSS_PENDING, GLOSS_READY]
    assert len(succeed.seen) == 1
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE kb_documents SET gloss_state = :s WHERE gloss_state = :p"),
            {"s": GLOSS_NOT_NEEDED, "p": GLOSS_PENDING},
        )


async def test_a_chunk_refused_again_and_again_is_closed_out_so_it_can_be_embedded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A `pending` chunk is never embedded, so one the provider always refuses must leave
    `pending` eventually or it stays out of the dense arm for ever."""
    import httpx

    tenant_id, _, _bodies = await _tenant_with_pending_chunks(TELUGU_BODY)

    async def _always_refuses(leg: Any, messages: Any, **kwargs: Any) -> _FakeOutcome:
        request = httpx.Request("POST", "https://provider.test/chat/completions")
        raise httpx.HTTPStatusError(
            "refused", request=request, response=httpx.Response(400, request=request)
        )

    async def _nothing_set_aside(_sweep: str) -> list[str]:
        return []

    async def _one() -> list[uuid.UUID]:
        return [tenant_id]

    monkeypatch.setattr(kb_gloss.chat, "complete", _always_refuses)
    monkeypatch.setattr(kb_gloss, "azure_credentials", lambda: ("res", "key", "deployment-abc"))
    monkeypatch.setattr(kb_gloss, "set_aside_ids", _nothing_set_aside)
    monkeypatch.setattr(kb_gloss, "tenants_holding_knowledge", _one)

    for _ in range(kb_gloss.MAX_GLOSS_REFUSALS - 1):
        await kb_gloss.write_knowledge_glosses({"job_try": 1})
    assert [s[0] for s in await _states(tenant_id)] == [GLOSS_PENDING]
    await kb_gloss.write_knowledge_glosses({"job_try": 1})
    assert [s[:2] for s in await _states(tenant_id)] == [(GLOSS_NOT_NEEDED, None)]
