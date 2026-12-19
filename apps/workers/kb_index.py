"""One client's published passages made findable across languages and by meaning, at once (D-1142).

A passage is found by its own words from the moment it is published. An English question finds a
Telugu one only once that has its English line, and a question in other words finds it only once
it has its vector. The two sweeps (`kb_gloss`, `kb_embeddings`) give it both within the hour; this
is the same work queued by the publish itself, and by the owner turning Pip on, so a fact taught
just before a call is found on it. The sweeps stay underneath: whatever this leaves, they do.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any, Final
from uuid import UUID

import httpx

from apps.api.billing.ai_quota import platform_brake_tripped
from apps.api.core.logging import get_logger
from apps.api.db.session import untenanted_session
from apps.api.kb.service import INDEX_KNOWLEDGE_JOB
from apps.workers import kb_embeddings, kb_gloss
from apps.workers.background_leg import background_leg
from apps.workers.extraction import azure_credentials
from apps.workers.set_aside import set_aside_ids

log = get_logger(__name__)

JOB_NAME: Final = INDEX_KNOWLEDGE_JOB
#: Most passages one run translates and embeds. A longer document finishes on the sweeps, so one
#: client's book cannot hold a worker or spend without end.
MAX_PASSAGES: Final = 100
#: Translating stops here and the embedding still runs, well inside the job's own limit.
GLOSS_BUDGET_S: Final = 180.0


async def index_knowledge(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    del ctx
    tenant_id = UUID(str(payload["tenant_id"]))
    translated = await _translate(tenant_id)
    # Free, and what makes a translation findable by its words (`kb_gloss.rekey_tenant`).
    await kb_gloss.rekey_tenant(tenant_id)
    embedded = 0
    leg = await kb_embeddings.ready_leg()
    if not isinstance(leg, str):
        try:
            embedded = await kb_embeddings.embed_tenant(
                tenant_id,
                leg=leg,
                limit=MAX_PASSAGES,
                excluded=await set_aside_ids(kb_embeddings.SET_ASIDE_SWEEP),
            )
        except (httpx.HTTPError, TimeoutError) as failure:
            # The passages stay pending and the sweep asks again; the provider's own alarm
            # is raised where it was called.
            log.warning(
                "kb_index_provider_failed",
                extra={"tenant_id": str(tenant_id), "error": type(failure).__name__},
            )
    log.info(
        "kb_indexed",
        extra={"tenant_id": str(tenant_id), "translated": translated, "embedded": embedded},
    )
    return f"translated={translated} embedded={embedded}"


async def _translate(tenant_id: UUID) -> int:
    chosen = background_leg(azure_credentials(), call="kb_gloss")
    if chosen is None:
        return 0
    async with untenanted_session() as session:
        if await platform_brake_tripped(session):
            return 0
    try:
        async with asyncio.timeout(GLOSS_BUDGET_S):
            done = await kb_gloss.gloss_tenant(
                tenant_id,
                # Not the cheap tier the sweep asks first (D-930), which may take minutes to
                # answer: the owner has just published and may ring the agent next.
                chosen=replace(chosen, flex=None),
                limit=MAX_PASSAGES,
                set_aside_chunks=await set_aside_ids(kb_gloss.SET_ASIDE_SWEEP),
            )
    except TimeoutError:
        log.info("kb_index_translation_unfinished", extra={"tenant_id": str(tenant_id)})
        return 0
    return done.translated


__all__ = ["GLOSS_BUDGET_S", "JOB_NAME", "MAX_PASSAGES", "index_knowledge"]
