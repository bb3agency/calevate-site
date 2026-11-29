"""KB ingestion → approval → publish (FLOWS §7).

The gate is the product: a client cannot change what their agent says to callers
without a human reading it first, because the agent speaks under the client's own PE
registration. These tests pin down the gate, the versioning, and the publish ordering.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from apps.api.core.errors import ProblemError
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.kb import service
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from tests.conftest import accept_agreements, create_org_with_receptionist
from tests.impersonation_grant_test import view_as_headers


async def give_agent_a_script(tenant_id: uuid.UUID, agent_id: uuid.UUID) -> uuid.UUID:
    """Give a fixture agent the applied script every LIVE agent really has (D-488).

    **WHY EVERY KB FIXTURE NEEDS THIS, AND WHY IT IS ONE FUNCTION.**
    `create_organization` mints the receptionist row with no `prompt_versions` row at all
    — FLOWS §1's step-3-before-step-7 state — and the KB fixtures then wrote
    `status = 'live'` and an `engine_agent_ref` over the top. That pair is a state
    production cannot reach: `publish_agent` refuses an agent with no script
    (`agents/service._assert_has_a_script`, which exists because the old default put a
    hardcoded English sentence on a Telugu clinic's phone line), so nothing can be live
    without one.

    It became load-bearing when publishing KNOWLEDGE started needing the agent's
    publishable configuration: on an engine that stores the knowledge linkage as agent
    state, an attach is an agent WRITE, so the publisher resolves the same `AgentConfig` a
    republish would send — and resolved it for an agent the fixtures had left
    unpublishable. The fix is the fixture, not the check.

    Three suites need it and it lives here once, because three copies of a fixture is how
    two of them end up describing different agents.
    """
    prompt_id = uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO prompt_versions (id, tenant_id, agent_id, version, body, "
                "created_at, updated_at) VALUES (:p, :t, :a, 1, :body, now(), now())"
            ),
            {
                "p": prompt_id,
                "t": tenant_id,
                "a": agent_id,
                "body": "You are the receptionist for this clinic. Answer callers' questions.",
            },
        )
        await session.execute(
            text("UPDATE agents SET system_prompt_id = :p, live_prompt_id = :p WHERE id = :a"),
            {"p": prompt_id, "a": agent_id},
        )
    return prompt_id


async def _tenant_with_published_agent() -> tuple[uuid.UUID, uuid.UUID]:
    created = await create_org_with_receptionist(
        name="KB Clinic",
        slug=f"kb-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    # The four agreements, accepted (migration a9d4e70c31b8) — supplied, never assumed
    # away, in the shape `arm_agent_for_outbound` established. Every dial, launch and
    # publish gate now refuses an organisation that has not accepted them, so a fixture
    # without this reports `agreements_not_accepted` in place of the answer under test.
    await accept_agreements(uuid.UUID(str(created["id"])))
    tenant_id, agent_id = created["id"], created["agent_id"]
    ref = f"fakeagent_kb_{uuid.uuid4().hex[:8]}"
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE agents SET engine_agent_ref = :r, status = 'live' WHERE id = :a"),
            {"r": ref, "a": agent_id},
        )
    await give_agent_a_script(tenant_id, agent_id)
    # UNDER THE TENANT, because that is the only session that may write a route since
    # migration `b8e2d47f0c19`: `engine_agent_routes` reads globally and writes only under
    # the tenant its row names, so an untenanted INSERT here is refused outright.
    async with tenant_session(uuid.UUID(str(tenant_id))) as session:
        await session.execute(
            text(
                "INSERT INTO engine_agent_routes (engine, engine_agent_ref, tenant_id, agent_id, "
                "active, created_at, updated_at) VALUES ('fake', :r, :t, :a, true, now(), now())"
            ),
            {"r": ref, "t": tenant_id, "a": agent_id},
        )
    return tenant_id, agent_id


def test_chunking_respects_paragraphs_and_the_cap() -> None:
    """A chunk cut mid-sentence becomes a sentence the agent reads aloud badly."""
    body = "\n\n".join(["Clinic hours are 9am to 8pm, Monday to Saturday."] * 30)
    chunks = service.chunk_text(body)
    assert chunks
    assert all(len(c) <= service.MAX_CHUNK_CHARS for c in chunks)
    assert all(c.strip().endswith(".") for c in chunks), "chunks end on a sentence"


def test_a_long_paragraph_is_split_on_sentence_ends() -> None:
    body = " ".join([f"Sentence number {i} explains a clinic policy." for i in range(60)])
    chunks = service.chunk_text(body)
    assert len(chunks) > 1
    assert all(len(c) <= service.MAX_CHUNK_CHARS for c in chunks)


def test_a_long_table_paragraph_never_splits_a_row() -> None:
    """A spreadsheet's rows arrive newline-joined with no full stops; a row cut in half
    puts an item in one chunk and its price in the next."""
    rows = [f"Item: Service package number {i} | Price: Rs {100 + i * 25}" for i in range(60)]
    chunks = service.chunk_text("\n".join(rows))
    assert len(chunks) > 1
    assert all(len(c) <= service.MAX_CHUNK_CHARS for c in chunks)
    for row in rows:
        holders = [c for c in chunks if row in c.split("\n")]
        assert len(holders) == 1, f"row split or lost: {row!r}"


def test_a_heading_stays_with_its_body() -> None:
    """Packing in order put a heading at the END of the chunk that had room for it and its
    body at the start of the next: the body was retrieved without the words a caller asks
    with, and the heading alone answered nothing."""
    first = "We are open from 10 am to 8 pm, Monday to Saturday. " * 11
    body = "Home delivery is free within 5 km and costs Rs 30 beyond that. " * 4
    text = f"Timings\n\n{first.strip()}\n\nDelivery\n\n{body.strip()}"
    chunks = service.chunk_text(text)
    assert len(chunks) == 2
    assert chunks[0].startswith("Timings\n\n") and "Delivery" not in chunks[0]
    assert chunks[1].startswith("Delivery\n\nHome delivery")


def test_a_heading_over_a_long_body_rides_on_its_first_piece() -> None:
    body = "\n".join(f"Item {n} | Price: Rs {100 + n}" for n in range(60))
    chunks = service.chunk_text(f"Room tariff\n\n{body}")
    assert chunks[0].startswith("Room tariff\n\nItem 0 |")
    assert all(c.strip() != "Room tariff" for c in chunks)
    assert all(len(c) <= service.MAX_CHUNK_CHARS + service.MIN_CHUNK_CHARS + 2 for c in chunks)


def test_double_danda_and_pipe_end_sentences() -> None:
    body = "ధర వంద రూపాయలు॥ " * 60 + "సమయం పది గంటలు| " * 60
    chunks = service.chunk_text(body)
    assert len(chunks) > 1
    assert all(c.endswith(("॥", "|")) for c in chunks)


def test_empty_content_produces_no_chunks() -> None:
    assert service.chunk_text("   \n\n  ") == []


def _dense(value: str) -> str:
    """Everything the client typed that is not whitespace, in order.

    The comparison unit for the losslessness property below. Whitespace cannot be
    compared directly and should not be: the chunker deliberately normalises it —
    paragraphs are stripped, sentence separators collapse to one space, a wrap point
    eats the space it cut on. None of that is content. A dropped WORD is.
    """
    return "".join(value.split())


#: Submissions whose shape used to lose text, plus the ordinary ones as controls.
#: Each is a body a client could paste into the one box the product offers them.
LOSSLESS_CASES: dict[str, str] = {
    # THE DEFECT. One paragraph, past the cap, with nothing the sentence splitter can
    # cut on — a pasted policy with no full stops, which is how people type. This
    # returned its first 700 characters and silently discarded the other 1,300.
    "run_on_with_no_sentence_end": "x" * 2000,
    # The same shape with real words, so the wrap has boundaries to respect.
    "run_on_of_words": " ".join(["telugu"] * 500),
    # A sentence past the cap FOLLOWED by a short one: the long sentence's tail used to
    # be truncated and the short sentence became the only complete chunk.
    "long_sentence_then_short": ("a" * 1500) + ". Fees are 500 rupees.",
    # Telugu's danda is a sentence end the splitter knows, so this one should split
    # cleanly — it is here to prove the fix did not change the path that already worked.
    "telugu_danda": "ఫీజు ఐదు వందల రూపాయలు। " * 60,
    # Ordinary prose, several paragraphs.
    "paragraphs": "\n\n".join(["Clinic hours are 9am to 8pm, Monday to Saturday."] * 30),
    # The boundary that produced an EMPTY chunk: a paragraph landing exactly on the cap
    # (and one under it) while the buffer is empty.
    "paragraph_at_the_cap": "y" * service.MAX_CHUNK_CHARS,
    "paragraph_one_under_the_cap": "y" * (service.MAX_CHUNK_CHARS - 1),
    # The empty chunk in the MIDDLE: an over-cap paragraph empties the buffer, then a
    # cap-sized paragraph arrives on it.
    "over_cap_then_at_cap": ("z" * 1000) + "\n\n" + ("w" * (service.MAX_CHUNK_CHARS - 1)),
    # Headings kept with their bodies, one over a body past the cap, two headings in a row,
    # and a heading with nothing after it.
    "headings": (
        "Menu\n\nBreakfast\n\n"
        + ("Idli and vada are served till 11 am every day. " * 20)
        + "\n\nDelivery\n\nFree within 5 km.\n\nNotes"
    ),
    # Newline-joined rows past the cap, one row itself past the cap among them.
    "table_rows_with_one_huge_row": "\n".join(
        [f"Row {i} | price {i * 10}" for i in range(40)]
        + ["q " * 600]
        + [f"Row {i} | price {i * 10}" for i in range(40, 80)]
    ),
}


@pytest.mark.parametrize("shape", sorted(LOSSLESS_CASES))
def test_chunking_never_drops_a_character_of_the_submission(shape: str) -> None:
    """Every non-whitespace character a client submitted reaches a chunk, in order.

    The approval gate is the product's central promise — a human reads the text before
    an agent says it — and it is a promise about the text the CLIENT wrote. Chunking
    that quietly drops the tail of a long sentence breaks it from the other side: the
    reviewer approves a faithful-looking preview of two thirds of a policy, the agent
    answers confidently from what survived, and nothing in the 201 (`chunks: 1`), the
    preview, or the audit log says a word was lost.

    Asserted as an EQUALITY on the dense text rather than as "roughly all of it": a
    tolerance is how a truncation of one sentence in fifty stays green forever.
    """
    body = LOSSLESS_CASES[shape]
    chunks = service.chunk_text(body)
    assert chunks, "a non-empty submission produced no chunks at all"
    assert _dense("".join(chunks)) == _dense(body), (
        f"{shape}: chunking lost "
        f"{len(_dense(body)) - len(_dense(''.join(chunks)))} characters of the submission"
    )


@pytest.mark.parametrize("shape", sorted(LOSSLESS_CASES))
def test_no_chunk_is_empty_and_none_runs_far_past_the_cap(shape: str) -> None:
    """Two shapes of nonsense a `kb_documents` row must never hold.

    An EMPTY chunk was reachable from a paragraph of exactly `MAX_CHUNK_CHARS` (or one
    below it) arriving while the buffer was empty: the packing test charged for a `\\n\\n`
    joiner that was not going to be written, took the else branch and appended the empty
    buffer. What that produced was a zero-length row in `kb_documents`, an empty box in
    the reviewer's preview, and a blank document inside the text pushed to the engine.

    The upper bound is `MAX + MIN + 2`, not `MAX`, and the slack is one named, deliberate
    thing: `chunk_text` folds a stub tail into its predecessor rather than leaving a
    two-word chunk to retrieve noisily. Asserting `<= MAX` would forbid the fold; leaving
    it unasserted would let a future wrap bug produce one chunk of the whole submission.
    """
    ceiling = service.MAX_CHUNK_CHARS + service.MIN_CHUNK_CHARS + 2
    for idx, chunk in enumerate(service.chunk_text(LOSSLESS_CASES[shape])):
        assert chunk.strip(), f"{shape}: chunk {idx} is empty"
        assert len(chunk) <= ceiling, f"{shape}: chunk {idx} is {len(chunk)} chars"


async def test_the_preview_a_reviewer_approves_is_the_whole_submission() -> None:
    """The losslessness property at the seam the gate actually runs on.

    `chunk_text` is a pure function and the tests above pin it as one. This is the same
    claim end to end — through `submit_source`, the `kb_documents` rows it writes, and
    the `preview` a reviewer reads — because the promise the client is given is about
    the workflow, not about a function they cannot see.
    """
    tenant_id, _agent_id = await _tenant_with_published_agent()
    body = "Our refund policy " + ("is explained to every caller in full " * 60)

    async with tenant_session(tenant_id) as session:
        submitted = await service.submit_source(
            session, tenant_id=tenant_id, name="Refunds", body=body
        )
        chunks = await service.preview(session, uuid.UUID(str(submitted["id"])))

    assert len(chunks) == submitted["chunks"]
    assert _dense("".join(str(c["content"]) for c in chunks)) == _dense(body)
    assert all(c["chars"] > 0 for c in chunks), "the reviewer was shown an empty chunk"


async def test_submitted_knowledge_is_not_live_until_approved_and_published() -> None:
    tenant_id, _agent_id = await _tenant_with_published_agent()
    async with tenant_session(tenant_id) as session:
        result = await service.submit_source(
            session,
            tenant_id=tenant_id,
            name="Clinic hours",
            body="We are open 9am to 8pm.\n\nSunday is closed.",
        )
    assert result["status"] == "pending_approval"

    # Publishing before approval must be refused — that IS the gate.
    async with tenant_session(tenant_id) as session:
        with pytest.raises(ProblemError) as exc:
            await service.publish_source(session, tenant_id=tenant_id, source_id=result["id"])
    assert exc.value.code == "kb_not_approved"

    async with tenant_session(tenant_id) as session:
        await service.approve_source(session, source_id=result["id"], approved_by=None)
        version = await service.publish_source(session, tenant_id=tenant_id, source_id=result["id"])
    assert version == 1

    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text("SELECT is_active, published_at FROM kb_sources WHERE id = :i"),
                {"i": result["id"]},
            )
        ).first()
    assert row is not None and row[0] is True and row[1] is not None


async def test_approving_twice_succeeds_once_and_keeps_the_first_approver() -> None:
    """The second approval is the same intent, already satisfied — a success, not a 409.

    Replaces an older test that asserted the opposite. What makes the repeat safe is the
    CAS, not the return value: the second call updates no row, so `approved_by` and
    `approved_at` still name the reviewer who actually signed off.
    """
    tenant_id, _agent_id = await _tenant_with_published_agent()
    reviewer = uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        result = await service.submit_source(
            session, tenant_id=tenant_id, name="FAQ", body="Parking is free."
        )
        assert await service.approve_source(session, source_id=result["id"], approved_by=reviewer)
        first_approved_at = (
            await session.execute(
                text("SELECT approved_at FROM kb_sources WHERE id = :s"), {"s": result["id"]}
            )
        ).scalar()

        changed = await service.approve_source(
            session, source_id=result["id"], approved_by=uuid.uuid4()
        )
        row = (
            await session.execute(
                text("SELECT approved_by, approved_at, status FROM kb_sources WHERE id = :s"),
                {"s": result["id"]},
            )
        ).first()
    assert changed is False, "the repeat reported itself as the approval"
    assert row is not None
    assert row[0] == reviewer, "a second click rewrote who signed off"
    assert row[1] == first_approved_at
    assert row[2] == "approved"


async def test_approving_a_source_nobody_can_see_is_a_404_not_a_conflict() -> None:
    """The third branch. An id no visible source has is absent, and a 409 would assert
    the opposite — that a row exists in some other state. Under RLS this is also the
    cross-tenant answer, which `kb_isolation_test` pins from the neighbour's side."""
    tenant_id, _ = await _tenant_with_published_agent()
    async with tenant_session(tenant_id) as session:
        with pytest.raises(ProblemError) as raised:
            await service.approve_source(session, source_id=uuid.uuid4(), approved_by=None)
    assert raised.value.status == 404
    assert raised.value.code == "not_found"


async def test_rejecting_twice_keeps_the_first_reason_and_approving_after_is_a_409() -> None:
    """Reject's own three branches, in one story a reviewer would recognise.

    The repeat is a success that rewrites nothing — a retry must not replace the reason
    the reviewer who first said no wrote — and approving afterwards is refused with the
    state NAMED, because "rejected" is the fact the operator needs and "conflict" is not.
    """
    tenant_id, _agent_id = await _tenant_with_published_agent()
    async with tenant_session(tenant_id) as session:
        result = await service.submit_source(
            session, tenant_id=tenant_id, name="Fees", body="Fees are 500."
        )
        assert await service.reject_source(
            session, source_id=result["id"], reason="Out of date since April."
        )
        assert (
            await service.reject_source(session, source_id=result["id"], reason="second thoughts")
            is False
        )
        reason = (
            await session.execute(
                text("SELECT rejection_reason FROM kb_sources WHERE id = :s"), {"s": result["id"]}
            )
        ).scalar()
        with pytest.raises(ProblemError) as raised:
            await service.approve_source(session, source_id=result["id"], approved_by=None)
    assert reason == "Out of date since April.", "the retry overwrote the reviewer's reason"
    assert raised.value.status == 409
    assert "rejected" in raised.value.detail


async def test_two_concurrent_approvals_produce_exactly_one_approval() -> None:
    """Two reviewers clicking Approve at once, on two connections.

    Exactly one is the approver — that is what the state predicate in the WHERE clause
    buys. A read-then-write would let both read `pending_approval`, both write, and the
    audit log would then carry two `kb.approved` rows for one approval with the second
    reviewer's name on the row.
    """
    tenant_id, _agent_id = await _tenant_with_published_agent()
    async with tenant_session(tenant_id) as session:
        result = await service.submit_source(
            session, tenant_id=tenant_id, name="Hours", body="Open 9 to 8."
        )
    source_id = result["id"]

    # Both sessions open and both callers inside the service before either statement
    # runs — see the campaign twin for why the barrier is not optional.
    both_ready = asyncio.Barrier(2)

    async def approve(reviewer: uuid.UUID) -> bool:
        async with tenant_session(tenant_id) as session:
            await both_ready.wait()
            return await service.approve_source(session, source_id=source_id, approved_by=reviewer)

    reviewers = (uuid.uuid4(), uuid.uuid4())
    outcomes = await asyncio.gather(*(approve(r) for r in reviewers))

    assert sorted(outcomes) == [False, True], f"two writers both won: {outcomes}"
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text("SELECT status, approved_by FROM kb_sources WHERE id = :s"), {"s": source_id}
            )
        ).first()
    assert row is not None and row[0] == "approved"
    assert row[1] in reviewers


async def test_publishing_a_new_version_archives_the_previous_one() -> None:
    """Rollback (FLOWS §7) is republishing an archived version, so exactly one version
    of a named source may be active at a time."""
    tenant_id, _agent_id = await _tenant_with_published_agent()

    async with tenant_session(tenant_id) as session:
        v1 = await service.submit_source(
            session, tenant_id=tenant_id, name="Hours", body="Open 9 to 8."
        )
        await service.approve_source(session, source_id=v1["id"], approved_by=None)
        await service.publish_source(session, tenant_id=tenant_id, source_id=v1["id"])

        v2 = await service.submit_source(
            session, tenant_id=tenant_id, name="Hours", body="Open 10 to 9."
        )
        assert v2["version"] == 2
        await service.approve_source(session, source_id=v2["id"], approved_by=None)
        await service.publish_source(session, tenant_id=tenant_id, source_id=v2["id"])

        rows = (
            await session.execute(
                text(
                    "SELECT version, is_active, status FROM kb_sources WHERE name = 'Hours' "
                    "ORDER BY version"
                )
            )
        ).all()

    assert [r[1] for r in rows] == [False, True], "only one version may be live"
    assert rows[0][2] == "archived", "the previous version is archived, not deleted"


async def test_an_unpublished_agent_is_given_no_vendor_copy() -> None:
    """Pushing a KB to an agent the engine has never seen would silently no-op, so nothing
    is pushed; the client's knowledge still goes live (D-689) and reaches the agent when it
    is published."""
    created = await create_org_with_receptionist(
        name="Draft Clinic",
        slug=f"draft-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    # The four agreements, accepted (migration a9d4e70c31b8) — supplied, never assumed
    # away, in the shape `arm_agent_for_outbound` established. Every dial, launch and
    # publish gate now refuses an organisation that has not accepted them, so a fixture
    # without this reports `agreements_not_accepted` in place of the answer under test.
    await accept_agreements(uuid.UUID(str(created["id"])))
    async with tenant_session(created["id"]) as session:
        submitted = await service.submit_source(
            session,
            tenant_id=created["id"],
            name="Anything",
            body="Some knowledge that should not reach a draft agent.",
        )
        await service.approve_source(session, source_id=submitted["id"], approved_by=None)
        await service.publish_source(session, tenant_id=created["id"], source_id=submitted["id"])
        assert await service._routes_of_source(session, submitted["id"]) == []


async def test_approval_lives_on_the_admin_surface_not_behind_impersonation() -> None:
    """The deadlock this layout avoids, asserted so it cannot be reintroduced.

    An admin reaches a tenant through impersonation, and impersonation is READ-ONLY
    (D-22). If approve/publish lived on the client-realm KB router they would be
    reachable only with a tenant context that refuses mutations — permanently
    un-callable. They belong on the admin router with the tenant named in the path.
    """
    from apps.api.core.rbac import iter_api_routes
    from apps.api.main import app

    paths = {r.path for r in iter_api_routes(app)}
    for action in ("approve", "reject", "publish"):
        assert f"/v1/kb/sources/{{source_id}}/{action}" not in paths
        assert f"/v1/admin/tenants/{{tenant_id}}/kb/{{source_id}}/{action}" in paths


async def test_the_approval_queue_is_readable_through_impersonation() -> None:
    """Regression: the admin console's KB queue could never be read.

    Both KB reads were gated on `kb:write`. The queue is read through impersonation, which
    refused every MUTATING permission, and `kb:write` is one — so the operator's approval
    screen 403'd on the list it exists to show. Reading what an agent knows is an agent
    read; only submitting changes what it says.

    THE RULE THE SWEEP BELOW ASSERTS OUTLIVES D-587 AND IS WHY IT IS STILL HERE. A view-as
    session may now exercise `kb:write`, so this particular 403 could no longer happen —
    but the sweep is over EVERY mutating permission, and six of them are still withheld
    (`copilot:use`, the platform authorities). A GET gated on one of those is invisible to
    a support session exactly as this one was, which is the defect class, not the
    instance.
    """
    import uuid as _uuid

    from apps.api.core.rbac import MUTATING_PERMISSIONS, iter_api_routes
    from apps.api.main import app

    assert "kb:write" in MUTATING_PERMISSIONS, "the premise: writing knowledge is a mutation"

    kb_reads = {
        (route.path, tuple(sorted(route.methods)))
        for route in iter_api_routes(app)
        if route.path.startswith("/v1/kb/") and "GET" in route.methods
    }
    assert kb_reads, "the KB read routes must still exist"
    for route in iter_api_routes(app):
        if not route.path.startswith("/v1/kb/") or "GET" not in route.methods:
            continue
        declared = (getattr(route, "openapi_extra", None) or {}).get("x-calevate-permission")
        assert declared not in MUTATING_PERMISSIONS, (
            f"{route.path} is a read gated on the mutating permission {declared!r}; "
            "an impersonating operator can never call it"
        )

    # And end to end: an operator viewing a client can see the queue.
    tenant_id, agent_id = await _tenant_with_published_agent()
    async with tenant_session(tenant_id) as session:
        await service.submit_source(
            session,
            tenant_id=tenant_id,
            name="Hours",
            body="The clinic is open 9am to 8pm, Monday to Saturday.",
            kind="text",
            uri=None,
            submitted_by=None,
        )
    slug = await _slug_of(tenant_id)
    admin_token = await _make_admin_token()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://api") as http:
        # A real grant, so the answers below are the view-as ruling rather than the grant
        # check refusing before that ruling is reached.
        headers = await view_as_headers(http, admin_token, slug, **{"X-Org-Slug": slug})
        listed = await http.get("/v1/kb/sources?status=pending_approval", headers=headers)
        submitted = await http.post(
            "/v1/kb/sources",
            headers=headers,
            json={"agent_id": str(agent_id), "name": "Sneaky", "body": "x" * 20, "kind": "text"},
        )
    assert listed.status_code == 200, listed.text
    assert len(listed.json()) == 1
    # ⚠ 201, NOT 403: D-587 classifies `kb:write` as writable in a view-as session —
    # correcting a client's knowledge on the phone to them is the support call this exists
    # for — and the submission lands in the same `pending_approval` queue anybody else's
    # does. Publishing it is still ours to do from the operator console
    # (`rbac.VIEW_AS_WITHHELD_ACTS["kb.self_approve"]`).
    assert submitted.status_code == 201, submitted.text
    del _uuid


async def _slug_of(tenant_id: uuid.UUID) -> str:
    from apps.api.db.session import admin_session

    async with admin_session() as session:
        return str(
            (
                await session.execute(
                    text("SELECT slug FROM organizations WHERE id = :t"), {"t": tenant_id}
                )
            ).scalar()
        )


async def _make_admin_token() -> str:
    admin_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                "VALUES (:id, 'Ops', 'superadmin', now(), now())"
            ),
            {"id": admin_id},
        )
    return f"dev:admin:{admin_id}"


async def test_two_people_submitting_one_source_name_at_once_get_two_versions() -> None:
    """A client's owner and manager both pasting an updated price list.

    `submit_source` numbers versions `MAX(version) + 1`, and that read-then-write let
    both callers compute the same number. The second INSERT then died on
    `uq_kb_sources_tenant_id_name_version` — a raw `IntegrityError`, which reaches the
    generic handler as a 500 plus a crash alert, for two clients doing something
    ordinary and permitted. Nothing was corrupted; a submission was simply lost with an
    internal error where the honest answer is "you were second".

    Both submissions must survive, as consecutive versions, both queued for review: the
    approval gate is the place a human decides which wording wins, and dropping one of
    them before a reviewer ever sees it moves that decision into a race.
    """
    tenant_id, agent_id = await _tenant_with_published_agent()
    both_ready = asyncio.Barrier(2)

    async def submit(body: str) -> dict[str, object]:
        async with tenant_session(tenant_id) as session:
            await both_ready.wait()
            return await service.submit_source(session, tenant_id=tenant_id, name="Fees", body=body)

    results = await asyncio.gather(
        submit("A consultation costs 500 rupees, payable at reception."),
        submit("A consultation costs 900 rupees, payable at reception."),
    )

    assert sorted(int(str(r["version"])) for r in results) == [1, 2], results
    assert all(r["status"] == "pending_approval" for r in results)
    assert len({r["id"] for r in results}) == 2

    async with tenant_session(tenant_id) as session:
        stored = (
            await session.execute(
                text(
                    "SELECT count(*) FROM kb_sources WHERE tenant_id = "
                    "(SELECT tenant_id FROM agents WHERE id = :a) AND name = 'Fees'"
                ),
                {"a": agent_id},
            )
        ).scalar()
    assert stored == 2, "a submission was lost"
