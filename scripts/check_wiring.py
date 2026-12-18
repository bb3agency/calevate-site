"""Guardrail: nothing is declared that nothing reaches (CLAUDE.md, "leave no
half-wired feature"; ENGINEERING-PRACTICES §2).

    A route nobody mounted, a job nobody registered, a column nobody reads and a
    migration nobody applied are not progress — they are defects that look like
    progress on a screen.

That rule was enforced by reading, and reading is the part that does not scale: each of
the four shapes below shipped in this repo and was caught by a person, late. D-29's
whole argument is that a rule which depends on human vigilance gets violated exactly
when the codebase grows fastest.

**Why an unmounted router is the one with teeth.** It does not merely do nothing. Every
sweep this repo relies on for authorization — `assert_policy_registry_complete` at boot,
`impersonation_reads_test`, `authz_audit_test`, `check_redaction_exposure` — enumerates
the routes of the LIVE app. A router nothing mounts is in none of those enumerations, so
it can carry a D-22 violation, an undeclared permission or a raw-PII response for as long
as it stays unmounted, and every one of those checks reports green. The day somebody
mounts it, the violation arrives with it. `apps/api/agents/publishing_routes.py` sat in
exactly that state, complete and tested.

WHAT THIS DOES NOT DO, AND WHY (see also the research note at the bottom of this file):

* Not a general dead-code scan. `vulture` and `deadcode` answer "is this symbol
  referenced", which on a FastAPI/SQLAlchemy/Pydantic codebase is a false-positive
  machine — decorator-registered handlers, ORM attributes and response-model fields are
  all "unreferenced" and all alive. This file asks four narrow, framework-aware
  questions instead, each with a live registry to compare against.
* Not "written but never read" — **`scripts/check_half_wired.py` is where that lives now**
  (D-235), along with the settings/exports/stubs/swallows/markers sweep. It stays a
  separate file because it judges POSITION and BODY rather than registry membership, so
  it needs baselines and this one does not. Distinguishing a write from a read needs a
  SQL parser (most of this repo's column access is raw `text()` SQL, per
  BACKEND-PATTERNS), so a column with a writer and no reader is NOT caught here. (This used to cite
  `agents.business_hours` as the live example; it has readers now — `business_hours.py`,
  the dashboard's `after_hours_basis` and the T0 compiler — so the example was fixed while
  the BLIND SPOT it illustrates remains exactly as described.)
  Named honestly rather than half-implemented: what is caught is the stronger and
  commoner form, a column no code touches at all.
* No GENERAL enum/`Literal`-member reachability check. An enum member is legitimately
  produced by a DB row, an engine payload or client input, so "no code path produces it"
  is not statically decidable here and a check that guessed would train people to add
  exemptions. Those values are constrained where they can be: CHECK constraints in the
  migration, and the engine conformance suite. **`FailureStage` is the one vocabulary
  where that argument does not apply**, and section 5 below does it: nothing outside this
  repository can produce a stage — no vendor sends one, no client types one, no column
  holds one — so a member with no emitter is not "unreached yet", it is an alarm
  published to operators in BACKEND-PATTERNS §8 that cannot fire. `QUEUE_ENQUEUE` was
  exactly that (D-412).
* No ARQ check of any kind, and that is a DIVISION OF LABOUR now rather than a gap.
  `scripts/check_job_wiring.py` (D-199) owns the background fleet: it asks the three-way
  question — defined, registered, enqueued — off the same kind of live registry this file
  uses for routes, and it is in `make guardrails` and CI beside this one. Keeping both
  scans here would mean one file importing `WorkerSettings` to answer a question about
  routers. (`cron()` takes the coroutine BY REFERENCE, so "a cron registered with no
  function" is still not expressible anywhere.) What this file's own test suite adds is in
  `tests/wiring_guard_test.py`: that `WorkerSettings` still IS those two lists.

AND A FIFTH SECTION THAT RUNS FIRST (D-176): three of the four questions above compare a
declaration against a registry, and a comparison whose LEFT side is empty answers yes for
everything. `blind_spots()` is what stops `WIRING: OK (0 routers all mounted)` — which is
what this file printed when the router scan was pointed at a directory that had moved.

Run: `uv run python -m scripts.check_wiring`  (also in `make guardrails`)
"""

from __future__ import annotations

import ast
import importlib
import re
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
API_ROOT = REPO_ROOT / "apps" / "api"
VOICE_RUNTIME_ROOT = REPO_ROOT / "apps" / "voice-runtime"
SCAN_ROOTS = (REPO_ROOT / "apps", REPO_ROOT / "packages")

# Modules that build a router somewhere other than module level, with the reason. The
# scan cannot see these, so `tests/wiring_guard_test.py` requires every route-owning
# module to be either visible or listed here — otherwise "invisible" and "mounted" look
# identical to this file.
DYNAMIC_ROUTER_MODULES: dict[str, str] = {
    "apps.api.core.health": (
        "the health router is built inside `health_router(...)` per service and mounted "
        "by `core.bootstrap.create_app`, so every service that boots has it by "
        "construction — there is no state in which it exists unmounted"
    ),
}

# Columns nothing in the tree touches, as of the day this guard landed. A BASELINE, not
# an allowlist: `stale_baseline()` fails on any entry whose column has since been wired,
# so the list can only shrink, and a NEW unwired column fails the guard outright. Every
# entry says what closes it — an entry that cannot say that is a defect wearing a
# comment (`check_redaction_exposure`'s KNOWN_SAFE_FIELDS is the precedent, and it is
# keyed per FIELD for the same reason: a model-level exemption would cover the next
# column somebody adds).
_D763_REASON = (
    "D-763: no code writes or reads this column any more; kept with its rows under hard "
    "rule 8's two-step and dropped by the D-763 drop migration next release"
)

_D1039_REASON = (
    "D-1039: `script_versions` replaced the one switch-back copy; nothing reads or writes it. "
    "Kept with its rows under hard rule 8's two-step; closes with the migration that drops "
    "the two columns"
)

_D770_REASON = (
    "D-770: call_engine_latency lost its only writer with Pipecat (D-763) and its reader with "
    "the stage-budget report; kept under hard rule 8's two-step and dropped next release"
)

_D775_REASON = (
    "D-775: the outbound sender attestation, its routes and its panel were removed, which "
    "deleted every writer and reader of `outbound_sender_attestations`. Kept with its rows "
    "under hard rule 8's two-step; closes with the migration that drops the table"
)

_D783_REASON = (
    "D-783: the first-campaign manual review, its routes, its gate and its screens were "
    "removed, which deleted every writer and reader of `first_campaign_reviews`. Kept with "
    "its rows under hard rule 8's two-step; closes with the migration that drops the table"
)

_D894_OPENER_REASON = (
    "D-894: script_line_changes is the record migration d7c2e9a4f6b1 writes so its downgrade can "
    "restore the stock Telugu opener on exactly the recorded steps; only that migration reads "
    "these columns, in alembic/ which this guard does not scan. Closes when the table is dropped "
    "once that migration can no longer be downgraded"
)

_D973_REASON = (
    "D-973: our caller-notes store was removed; nothing writes or reads this column. Kept "
    "with its rows under hard rule 8's two-step; closes with the D-973 follow-up migration "
    "that drops it with `caller_memories`"
)

_MATERIALS_REASON = (
    "D-996/D-999: the company training's materials were retired for What your agents know "
    "(D-996), and a campaign's became picks of it (`campaign_sources`; migration "
    "e3c7a1d9b4f2 read this column once to carry them over), so nothing reads or writes "
    "either column now. Kept "
    "with its rows under hard rule 8's two-step; closes with the migration that drops "
    "`campaign_materials` and `company_training_materials`"
)

_D1124_REASON = (
    "D-1124: a retired engine was taken out (its workspaces, BYOK switches, signed webhooks and "
    "call-start secrets, content deletion, charge and agent moves, hot facts, the knowledge "
    "copies on its agents and their drift check), so nothing "
    "reads or writes these columns now. Kept with their rows under hard rule 8's two-step; "
    "closes with the next release's migration that drops them"
)

UNWIRED_BASELINE: dict[str, str] = {
    # A superseded column, kept one release after its last writer (hard rule 8).
    "Campaign.script_live_version": "a campaign's script is its own engine agent's (D-1003)",
    # D-1124: one reason, one entry per column.
    "AgentHotFacts.budget_chars": _D1124_REASON,
    "AgentHotFacts.used_chars": _D1124_REASON,
    "AgentWorkspaceMove.alarmed_code": _D1124_REASON,
    "AgentWorkspaceMove.moved_at": _D1124_REASON,
    "Call.engine_content_delete_requested_at": _D1124_REASON,
    "Call.engine_content_recordings_pending": _D1124_REASON,
    "EngineAgentRoute.call_start_secret_ciphertext": _D1124_REASON,
    "EngineAgentRoute.call_start_secret_dek_nonce": _D1124_REASON,
    "EngineAgentRoute.call_start_secret_dek_wrapped": _D1124_REASON,
    "EngineAgentRoute.call_start_secret_kek_version": _D1124_REASON,
    "EngineAgentRoute.call_start_secret_nonce": _D1124_REASON,
    "EngineAgentRoute.facts_digest": _D1124_REASON,
    "EngineAgentRoute.facts_kb_ref": _D1124_REASON,
    "EngineAgentRoute.kb_drift_checked_at": _D1124_REASON,
    "EngineAgentRoute.kb_drift_detected_at": _D1124_REASON,
    "EngineAgentRoute.kb_drift_state": _D1124_REASON,
    # No engine puts a ceiling on our instructions, so the company training is never cut.
    "EngineAgentRoute.published_training_cut_chars": _D1124_REASON,
    "EngineAgentRoute.webhook_checked_at": _D1124_REASON,
    "EngineAgentRoute.webhook_secret_ciphertext": _D1124_REASON,
    "EngineAgentRoute.webhook_secret_dek_nonce": _D1124_REASON,
    "EngineAgentRoute.webhook_secret_dek_wrapped": _D1124_REASON,
    "EngineAgentRoute.webhook_secret_kek_version": _D1124_REASON,
    "EngineAgentRoute.webhook_secret_nonce": _D1124_REASON,
    "EngineVoiceCloneCopy.vendor_clone_id": _D1124_REASON,
    "KbUpload.document_key": _D1124_REASON,
    "KbUpload.document_sha256": _D1124_REASON,
    "EngineVoiceCloneCopy.vendor_voice_id": _D1124_REASON,
    "Organization.call_lines_applied": _D1124_REASON,
    "Organization.call_lines_applied_at": _D1124_REASON,
    "PlatformState.developer_retention_checked_at": _D1124_REASON,
    "PlatformState.developer_retention_days": _D1124_REASON,
    "PlatformState.developer_retention_plan_days": _D1124_REASON,
    "PlatformState.own_model_developer_checked_at": _D1124_REASON,
    "PlatformState.own_model_developer_enabled_at": _D1124_REASON,
    "PlatformState.own_model_developer_error_code": _D1124_REASON,
    "PlatformState.studio_developer_ready": _D1124_REASON,
    "PlatformVoiceCatalogEntry.sample_object_key": _D1124_REASON,
    "TenantEngineWorkspace.agent_allowance": _D1124_REASON,
    "TenantEngineWorkspace.business_checked_at": _D1124_REASON,
    "TenantEngineWorkspace.business_document_id": _D1124_REASON,
    "TenantEngineWorkspace.external_ref": _D1124_REASON,
    "TenantEngineWorkspace.last_error_code": _D1124_REASON,
    "TenantEngineWorkspace.own_model_checked_at": _D1124_REASON,
    "TenantEngineWorkspace.own_model_enabled_at": _D1124_REASON,
    "TenantEngineWorkspace.own_model_error_code": _D1124_REASON,
    "TenantEngineWorkspace.provisioned_at": _D1124_REASON,
    "TenantEngineWorkspace.retention_checked_at": _D1124_REASON,
    "TenantEngineWorkspace.retention_days": _D1124_REASON,
    "TenantEngineWorkspace.retention_error_code": _D1124_REASON,
    "TenantEngineWorkspace.retention_plan_days": _D1124_REASON,
    "TenantEngineWorkspace.studio_checked_at": _D1124_REASON,
    "TenantEngineWorkspace.studio_enabled_at": _D1124_REASON,
    "TenantEngineWorkspace.studio_error_code": _D1124_REASON,
    # D-1005 retired the sweep of agent scripts that wrote and read it; kept under hard rule
    # 8's two-step, closes with the migration that drops it.
    "Agent.script_checked_version": "the sweep of live agent scripts (D-989) is retired",
    "CampaignMaterial.kb_upload_id": _MATERIALS_REASON,
    "CompanyTrainingMaterial.kb_upload_id": _MATERIALS_REASON,
    "Call.caller_memory_state": _D973_REASON,
    "ScriptLineChange.after_text": _D894_OPENER_REASON,
    "ScriptLineChange.before_text": _D894_OPENER_REASON,
    "ScriptLineChange.stage_index": _D894_OPENER_REASON,
    # D-783: one reason, one entry per table-specific column.
    "FirstCampaignReview.decided_by_admin_id": _D783_REASON,
    "FirstCampaignReview.decision_note": _D783_REASON,
    "FirstCampaignReview.decision_source": _D783_REASON,
    "FirstCampaignReview.reviewed_campaign_id": _D783_REASON,
    # D-775: one reason, one entry per table-specific column.
    "OutboundSenderAttestation.attested_by": _D775_REASON,
    "OutboundSenderAttestation.phone_number_id": _D775_REASON,
    "OutboundSenderAttestation.state": _D775_REASON,
    "OutboundSenderAttestation.statement_version": _D775_REASON,
    "CallEngineLatency.parse_warnings": _D770_REASON,
    "CallEngineLatency.time_to_first_audio_ms": _D770_REASON,
    # D-763: one reason, one entry per column.
    "Agent.knowledge_pack_recorded_at": _D763_REASON,
    "Agent.knowledge_pack_sha256": _D763_REASON,
    "AgentConfigAttestation.agent_config_version_id": _D763_REASON,
    "AgentConfigAttestation.prompt_sha256": _D763_REASON,
    "AgentConfigVersion.composed_prompt": _D763_REASON,
    "AgentConfigVersion.model_config_sha256": _D763_REASON,
    "AgentConfigVersion.prompt_sha256": _D763_REASON,
    "Call.knowledge_state": _D763_REASON,
    "CarrierComplianceApplication.carrier_application_id": _D763_REASON,
    "CarrierComplianceApplication.document_filename": _D763_REASON,
    "CarrierComplianceApplication.document_object_ref": _D763_REASON,
    "CarrierComplianceApplication.signed_application_ref": _D763_REASON,
    "PipecatAgent.agent_config_version_id": _D763_REASON,
    "PipecatAgent.resolved_config": _D763_REASON,
    # ONE reason, two entries: the registry is keyed per column (see above).
    "AutodialerNotice.access_provider": (
        "D-941 asks numbers, a date and an attestation, not the provider and objective the "
        "D-637 notice recorded; nothing reads or writes them. Kept with the D-637 rows under "
        "hard rule 8; closes with the migration that drops the two columns"
    ),
    "AutodialerNotice.objective": (
        "D-941 asks numbers, a date and an attestation, not the provider and objective the "
        "D-637 notice recorded; nothing reads or writes them. Kept with the D-637 rows under "
        "hard rule 8; closes with the migration that drops the two columns"
    ),
    "AutodialerNotice.notice_reference": (
        "D-941 as amended 30 Oct 2026: the client authorises WHYB Voice and files nothing, so it "
        "gives no reference; our filing reference lives in `a2p_number_filings`. Kept with the "
        "D-637 and version-1 rows under hard rule 8; closes with the migration that drops it"
    ),
    "Campaign.script_before_pip": _D1039_REASON,
    "Campaign.script_before_pip_at": _D1039_REASON,
    "Agent.escalation_config": (
        "D-533 stopped writing it (the handover roster moved to `agent_handoff_members`) and "
        "D-695 removed its last reader, the admin intake's fallback. Kept under hard rule 8's "
        "two-step; closes with the DROP migration that also drops `agents.business_hours` "
        "and `organizations.intake`"
    ),
    # ONE reason, two entries, because this registry is keyed per column and a
    # model-level exemption would cover the next column somebody adds to either table.
    "User.clerk_user_id": (
        "D-177 deleted every writer and every reader when it deleted Clerk. The column "
        "survives one release under hard rule 8's two-step — never DROP in the release "
        "that stops writing — so the rows Clerk created stay identifiable while a "
        "question about them can still arrive. Closes with the DROP migration, which is "
        "AUTH-MIGRATION §5 step 7 and is deliberately not in D-177"
    ),
    "AdminUser.clerk_user_id": (
        "same two-step as User.clerk_user_id and closed by the same migration. Its last "
        "reader was the ops console's 'who set this key' fallback (`ops/config_service`, "
        "`ops/secret_service`), which now falls back to the admin id — a value that is "
        "present for every operator rather than only for the Clerk-era ones"
    ),
    "Agent.engine_staging_ref": (
        "D-39 two-speed publishing: the staging-side engine ref. `agents/publishing.py` "
        "currently stages through `engine_agent_ref` only; closes when the engine "
        "adapter gains a staging clone (pilot gate 5)"
    ),
    "Campaign.engine_campaign_ref": (
        "the id Bolna's own campaign object would carry. TRD §5 lists engine campaigns "
        "as UNVERIFIED, so dispatch runs in our layer and writes nothing here; closes "
        "with the campaign built-in verification or is dropped in a two-step (rule 8)"
    ),
    "Call.consent_recording": (
        "recording consent per call. The disclosure line is enforced and logged, but "
        "the engine reports no per-call recording consent; `consent_ledger` is the "
        "ledger of record until it does"
    ),
    "KbRetrievalLog.query": (
        "deliberate and dated — see the class docstring in apps/api/kb/models.py. It "
        "would hold raw caller utterances in a table with no `text_redacted` "
        "counterpart, so hard rule 5 blocks the obvious producer outright"
    ),
    "KbRetrievalLog.top_score": (
        "deliberate and dated — see the class docstring in apps/api/kb/models.py. "
        "In-call retrieval happens inside the engine (D-33) and neither engine surface "
        "reports a retrieval outcome; a producer becomes possible at pilot gate 8"
    ),
    "KbRetrievalLog.latency_ms": (
        "same deferral as KbRetrievalLog.top_score — inventing a latency for a "
        "retrieval we did not perform is worse than an empty column"
    ),
}

_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


# --- 1. routers ---------------------------------------------------------------


def _python_files(root: Path) -> Iterator[Path]:
    for path in sorted(root.rglob("*.py")):
        if "__pycache__" in path.parts or path.name.endswith("_test.py"):
            continue
        yield path


def _module_name(path: Path) -> str:
    """Import name for a file, honouring D-18's hyphenated service directory.

    `apps/voice-runtime/` is not a legal module path, which is why `lint-imports`
    cannot see it at all (grimp walks packages). It runs with `--app-dir`, so its
    modules import by bare stem — the same way `main:app` does under uvicorn.
    """
    if VOICE_RUNTIME_ROOT in path.parents:
        return path.stem
    return ".".join(path.relative_to(REPO_ROOT).with_suffix("").parts)


def declared_routers() -> list[tuple[str, str]]:
    """`(module, attribute)` for every module-level `X = APIRouter(...)`.

    Read off the AST rather than by importing and scanning `dir()`: a module-level
    declaration is the thing the repo's convention promises, and the AST sees it whether
    or not the module imports cleanly in this process. Module level ONLY — a router
    inside a function is a factory, handled by `DYNAMIC_ROUTER_MODULES`.
    """
    found: list[tuple[str, str]] = []
    for root in (API_ROOT, VOICE_RUNTIME_ROOT):
        for path in _python_files(root):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in tree.body:  # module level only
                if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Call):
                    continue
                func = node.value.func
                name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
                if name != "APIRouter":
                    continue
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        found.append((_module_name(path), target.id))
    return found


def mounted_endpoints() -> set[Any]:
    """Endpoint functions the two live apps will actually serve.

    Endpoint IDENTITY, not path strings: `include_router` copies route objects but
    carries the same function object across, so this compares the router's contents to
    the app's contents without matching on anything a rename could break.
    """
    from apps.api.core.rbac import iter_api_routes
    from apps.api.main import app as api_app

    if str(VOICE_RUNTIME_ROOT) not in sys.path:
        sys.path.insert(0, str(VOICE_RUNTIME_ROOT))
    voice_app = importlib.import_module("main").app

    return {route.endpoint for app in (api_app, voice_app) for route in iter_api_routes(app)}


def unmounted_routers(
    declared: Iterable[tuple[str, str]] | None = None,
    mounted: set[Any] | None = None,
) -> list[str]:
    """Routers with routes that no app serves.

    `mounted` is injectable for the same reason `check_redaction_exposure`'s allowlist
    is: an exemption — or a registry — nobody can take away in a test is one nobody can
    prove still sees anything (`tests/wiring_guard_test.py` reconstructs the
    publishing-routes state with it).
    """
    routers = list(declared_routers() if declared is None else declared)
    live = mounted_endpoints() if mounted is None else mounted
    offenders: list[str] = []

    for module, attribute in routers:
        router = getattr(importlib.import_module(module), attribute, None)
        # `getattr(..., "endpoint", None)`, not `route.endpoint`. A nested
        # `include_router` leaves an `_IncludedRouter` marker in `router.routes`
        # which has no `.endpoint`, and reading it raised AttributeError — so this
        # guard CRASHED on a repo shape rather than judging it, which is the worst
        # way for executable governance to fail: it looks like a broken tool, not a
        # finding, and the reflex is to work around the guard. Markers carry no
        # endpoint identity of their own and the routes they stand for are judged
        # under their own module, so dropping them loses nothing.
        endpoints = {
            endpoint
            for route in getattr(router, "routes", [])
            if (endpoint := getattr(route, "endpoint", None)) is not None
        }
        if not endpoints:
            # A router with no routes cannot be half-wired; it is scaffolding, and the
            # first route added to it will be judged here.
            continue
        missing = endpoints - live
        if missing == endpoints:
            offenders.append(
                f"{module}.{attribute}: declares {len(endpoints)} route(s) and the app "
                "mounts none of them — invisible to the boot RBAC assertion and to every "
                "route-table sweep. Add it to `_mount_routers` in apps/api/main.py."
            )
        elif missing:
            names = sorted(getattr(endpoint, "__name__", "?") for endpoint in missing)
            offenders.append(
                f"{module}.{attribute}: partially mounted — {names} are on the router and "
                "not in the app. `include_router` copies the routes that exist WHEN IT IS "
                "CALLED, so a route decorated after the mount call is silently dropped."
            )
    return offenders


# --- 2. migrations ------------------------------------------------------------


def _script_directory(alembic_dir: Path) -> Any:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    config = Config()
    config.set_main_option("script_location", str(alembic_dir))
    return ScriptDirectory.from_config(config)


def migration_head(alembic_dir: Path | None = None) -> str:
    heads = _script_directory(alembic_dir or REPO_ROOT / "alembic").get_heads()
    return str(heads[0])


def migration_base(alembic_dir: Path | None = None) -> str:
    """The first revision — the one whose `down_revision` is None."""
    script = _script_directory(alembic_dir or REPO_ROOT / "alembic")
    oldest = list(script.iterate_revisions(migration_head(alembic_dir), "base"))[-1]
    return str(oldest.revision)


def unreachable_migrations(alembic_dir: Path | None = None) -> list[str]:
    """Revisions `alembic upgrade head` would not apply.

    Alembic's own `ScriptDirectory` walks the revision map, so this is the same graph
    the migration runner uses rather than a re-implementation of it (the documented
    single-head check: `get_heads()` is longer than one when a branch exists —
    alembic.sqlalchemy.org/en/latest/api/script.html). Two agents generating a
    migration in the same afternoon is all it takes, and the loser's tables exist in
    the file, in review, and in nobody's database.
    """
    script = _script_directory(alembic_dir or REPO_ROOT / "alembic")
    heads = script.get_heads()
    if len(heads) <= 1:
        return []
    # The trunk is the head with the longest ancestry, not `heads[0]` — the order
    # alembic returns them in is not defined, and picking the wrong one would report
    # every real migration in the repo as the orphan.
    primary = max(heads, key=lambda head: len(list(script.iterate_revisions(head, "base"))))
    reachable = {revision.revision for revision in script.iterate_revisions(primary, "base")}
    return [
        f"revision {revision.revision} ({Path(revision.path).name}) is on a second head — "
        f"`alembic upgrade head` from {primary} never reaches it. Merge the branch "
        "(`alembic merge`) or re-parent the migration."
        for head in heads[1:]
        for revision in script.iterate_revisions(head, "base")
        if revision.revision not in reachable
    ]


# --- 3. columns ---------------------------------------------------------------


def _model_files(roots: Iterable[Path]) -> list[Path]:
    """Where columns are DECLARED: `models.py` plus the mixin base they inherit from."""
    files: list[Path] = []
    for root in roots:
        files += [path for path in _python_files(root) if path.name in ("models.py", "base.py")]
    return files


def _declared_columns(model_files: Iterable[Path]) -> dict[str, Path]:
    """`{Model.column: file}` for every `Mapped[...]` attribute."""
    columns: dict[str, Path] = {}
    for path in model_files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            for statement in node.body:
                if not isinstance(statement, ast.AnnAssign):
                    continue
                target = statement.target
                if not isinstance(target, ast.Name):
                    continue
                if "Mapped" in ast.unparse(statement.annotation):
                    columns[f"{node.name}.{target.id}"] = path
    return columns


def _docstring_nodes(tree: ast.AST) -> set[int]:
    """Ids of the Constant nodes that are docstrings — prose, not wiring."""
    ids: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        first = node.body[0] if node.body else None
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            ids.add(id(first.value))
    return ids


def _referenced_names(path: Path) -> set[str]:
    """Every name this file could be touching a column by.

    Structural, with one deliberate exception. Attribute access, keyword arguments,
    bare names and annotated fields come off the AST — a Pydantic response field named
    for the column IS a read, and a `Model(col=...)` keyword IS a write. The exception
    is string constants, tokenized: most column access in this repo is raw `text()`
    SQL (BACKEND-PATTERNS §3), and a scan that ignored strings would call the entire
    admin intake module unwired. Docstrings are excluded, because a half-wired column
    is usually DESCRIBED somewhere — counting prose as wiring would blind the check
    precisely where the bug lives. Comments never reach the AST at all.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    docstrings = _docstring_nodes(tree)
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.keyword) and node.arg:
            names.add(node.arg)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
        ):
            names.update(_IDENTIFIER.findall(node.value))
    return names


def unwired_columns(
    roots: Iterable[Path] | None = None,
    baseline: dict[str, str] | None = None,
) -> list[str]:
    """Columns no non-model file mentions in any executable position.

    Blind by construction on columns whose name is a common word (`status`, `tier`,
    `query`): some unrelated variable will mention it. That is the safe direction —
    this check misses rather than accuses, because a guardrail with false positives
    trains people to add exemptions until it means nothing.
    """
    scan_roots = SCAN_ROOTS if roots is None else tuple(roots)
    known = UNWIRED_BASELINE if baseline is None else baseline
    model_files = _model_files(scan_roots)
    columns = _declared_columns(model_files)

    mentioned: set[str] = set()
    for root in scan_roots:
        for path in _python_files(root):
            if path in model_files:
                continue
            mentioned |= _referenced_names(path)

    return sorted(
        f"{key} ({path.relative_to(REPO_ROOT) if REPO_ROOT in path.parents else path.name})"
        for key, path in columns.items()
        if key.split(".")[1] not in mentioned and key not in known
    )


# --- 5. alarm stages nothing can emit -----------------------------------------------
#
# D-412, recovered from an abandoned branch. The docstring at the top of this file refuses
# a GENERAL enum-reachability check and that refusal still stands: an enum member is
# legitimately produced by a DB row, a vendor payload or client input, so "nothing
# produces it" is not statically decidable for `KB_STATUSES` or the business types.
#
# `FailureStage` is the exception, and it is decidable because of a property of the
# VOCABULARY rather than a heuristic: NOTHING OUTSIDE THIS REPOSITORY CAN PRODUCE A STAGE.
# It is an argument WE pass; no vendor sends one, no client types one, no column holds
# one. So a member with no emitter is not "unreached yet" — it is an alarm that cannot
# fire, published in BACKEND-PATTERNS §8 as one an operator can expect. That is worse than
# a missing alarm: it is a promise, and the operator who reads the taxonomy at 3am
# concludes from the silence that the pipeline leg it names is healthy. `QUEUE_ENQUEUE`
# sat in the type and in the docs table with no emitter anywhere.
#
# TWO EMITTER SHAPES, and missing the second is how this check would become a
# false-positive generator. A stage reaches `alert()` either as its first positional
# argument, or as `ProblemError(failure_stage=...)` — `core/errors.py`'s handler alerts
# with `exc.failure_stage`, so a `raise ProblemError(failure_stage="CORE_LOGIC")` IS an
# emitter and a scan that only read `alert(...)` would call a live stage dead the day its
# last direct call site moved behind a raise.
#
# Non-Python emitters are real and are NOT exempted by hand: `HOST_BACKUP` is sent by
# `scripts/backup/notify.sh` from outside Python entirely, so the scan reads shell scripts
# too and FINDS it there. An exemption list would have covered the next dead stage as
# happily as it covered that live one.
_STAGE_EMITTER_GLOBS = ("*.py", "*.sh")
#: The keyword through which a stage reaches `alert()` indirectly. `stage` is `alert`'s own
#: parameter name; `failure_stage` is `ProblemError`'s and the log record's.
_STAGE_KEYWORDS = frozenset({"stage", "failure_stage"})


def _alert_call_stages(tree: ast.AST) -> set[str]:
    """Every stage value one module can pass, by either emitter shape."""
    stages: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
        if name == "alert" and node.args:
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                stages.add(first.value)
        for keyword in node.keywords:
            if (
                keyword.arg in _STAGE_KEYWORDS
                and isinstance(keyword.value, ast.Constant)
                and isinstance(keyword.value.value, str)
            ):
                stages.add(keyword.value.value)
    return stages


def declared_alarm_stages() -> tuple[str, ...]:
    from typing import get_args

    from apps.api.core.alerting import FailureStage

    return tuple(str(stage) for stage in get_args(FailureStage))


def emitted_alarm_stages(
    *, roots: Iterable[Path] | None = None, stages: Iterable[str] | None = None
) -> set[str]:
    """Which stage values anything in this repo can actually send.

    `roots`/`stages` are injectable for the reason `unwired_columns` takes them: the thing
    under test is A SCAN OVER A TREE, and a test that monkeypatched the live tree would be
    testing the monkeypatch.
    """
    scan_roots = tuple(roots) if roots is not None else (*SCAN_ROOTS, REPO_ROOT / "scripts")
    vocabulary = tuple(stages) if stages is not None else declared_alarm_stages()
    emitted: set[str] = set()
    shell_text: list[str] = []
    for root in scan_roots:
        for pattern in _STAGE_EMITTER_GLOBS:
            for path in root.rglob(pattern):
                if path.suffix == ".py":
                    # A test passing a stage proves the alerter ACCEPTS it, never that
                    # anything SENDS it — which is the whole question here.
                    if path.name.endswith("_test.py"):
                        continue
                    try:
                        emitted |= _alert_call_stages(ast.parse(path.read_text(encoding="utf-8")))
                    except SyntaxError:
                        continue
                else:
                    shell_text.append(path.read_text(encoding="utf-8"))
    joined = "\n".join(shell_text)
    emitted |= {stage for stage in vocabulary if stage in joined}
    return emitted


def unemittable_alarm_stages(
    *, roots: Iterable[Path] | None = None, stages: Iterable[str] | None = None
) -> list[str]:
    declared = tuple(stages) if stages is not None else declared_alarm_stages()
    if not declared:
        # This section's own blind spot, and it belongs HERE rather than in
        # `blind_spots()`: the subject is imported rather than scanned off the tree, so an
        # empty `FailureStage` is the one way it can go quiet, and the check that notices
        # is one line away from the import that would have failed.
        return ["FailureStage is empty — this section can no longer see its own subject"]
    emitted = emitted_alarm_stages(roots=roots, stages=declared)
    return [
        f"FailureStage member {stage!r} is emitted by nothing — no `alert({stage!r}, ...)`, "
        f"no `failure_stage={stage!r}` and no host-side emitter names it. "
        "BACKEND-PATTERNS §8 publishes these stages to operators, so a member with no "
        "emitter is an alarm somebody will wait for and never receive. Wire it or delete "
        "it (and its row in the docs table)."
        for stage in declared
        if stage not in emitted
    ]


def blind_spots() -> list[str]:
    """Has the tree moved out from under this check? (D-176)

    Three of the four questions below are "is this declaration in that registry", and a
    comparison whose LEFT side is empty answers yes for everything. `unmounted_routers`
    was the live instance: `declared_routers()` walks `apps/api` and `apps/voice-runtime`
    with `rglob`, a missing directory yields nothing without raising, and the section then
    reports no offenders — `WIRING: OK (0 routers all mounted)`. `stale_baseline` covers
    the column half by accident (every baseline entry would name a column that no longer
    exists), and accident is not the standard the audit that found this asked for.

    Floors rather than "> 0" where a floor means something: the tree declares 47 routers
    and 529 `Mapped[...]` columns today, so a scan returning three of either is looking at
    the wrong place even though it is not looking at an empty one. An order of magnitude
    below the real counts, because the question is "is this registry still populated" and
    a floor that tracked the real number would fail on every deletion.
    """
    failures: list[str] = []
    routers = declared_routers()
    if len(routers) < 10:
        failures.append(
            f"only {len(routers)} module-level APIRouter declaration(s) found under "
            f"{API_ROOT.name}/ and {VOICE_RUNTIME_ROOT.name}/ — the scan is looking at the "
            "wrong place, and section 1 reports every router as mounted when it can see none"
        )
    if not mounted_endpoints():
        failures.append(
            "neither live app exposes a single endpoint, so `unmounted_routers` is "
            "comparing every declared router against an empty route table — which reports "
            "OK only because it can no longer see what mounting means"
        )
    columns = _declared_columns(_model_files(SCAN_ROOTS))
    if len(columns) < 100:
        failures.append(
            f"only {len(columns)} `Mapped[...]` column(s) found under "
            f"{[root.name for root in SCAN_ROOTS]} — section 3 is judging a fraction of the "
            "schema and would report OK on a column nothing touches"
        )
    return failures


def stale_baseline() -> list[str]:
    """The baseline may only shrink, and only by wiring something.

    Two ways it rots: an entry for a column that no longer exists (a hole waiting for
    the next column to land on that name), and an entry for a column somebody has since
    wired (a permanent excuse for a fixed problem). Both fail.

    **THE SECOND ONE NEEDS BETTER EVIDENCE THAN THE FIRST HALF OF THIS FILE DOES, and it
    used to use the same evidence.** `unwired_columns` matches a BARE COLUMN NAME anywhere
    outside the model files, and says so in its own docstring: it is "blind by construction
    on columns whose name is a common word (`status`, `tier`, `query`)". That blindness is
    the safe direction there — the check MISSES rather than accuses, so an unwired column
    can hide behind an unrelated variable and nobody is wrongly blamed.

    Inverted through this function it stopped being safe. `KbRetrievalLog.query` is a DATED
    hard-rule-6 deferral — the column would hold raw caller utterances in a table with no
    `text_redacted` counterpart — and a sibling merge added an unrelated `.query` elsewhere
    in the tree. Nothing reads or writes the column; the only mentions of `KbRetrievalLog`
    anywhere are its model, two documents and three tests. The gate nonetheless demanded the
    exemption be deleted, i.e. it asked for a live redaction deferral to be dropped on the
    evidence of a name collision — an ACCUSATION built on a signal documented as unreliable
    for exactly this name.

    So the stale half asks for the mention to be attributable: the file must also name the
    MODEL. That cannot prove the column is used, and does not try to — it removes the
    collision class while keeping every real wiring (code that touches a column is
    overwhelmingly in a file that names its model or imports it). A residual false NEGATIVE
    here just leaves a stale exemption in place one release longer, which is the direction
    this file already chose everywhere else.
    """
    model_files = _model_files(SCAN_ROOTS)
    columns = _declared_columns(model_files)
    still_unwired = set(unwired_columns(baseline={}))
    attributable = _names_mentioned_beside_their_model(
        model_files, {key.split(".", 1)[0] for key in UNWIRED_BASELINE}
    )
    failures: list[str] = []
    for key in sorted(UNWIRED_BASELINE):
        model, column = key.split(".", 1)
        if key not in columns:
            failures.append(f"UNWIRED_BASELINE entry {key} names no column — remove it")
        elif not any(offender.startswith(f"{key} ") for offender in still_unwired):
            if column not in attributable.get(model, frozenset()):
                # Name collision, not wiring. See this function's docstring.
                continue
            failures.append(
                f"UNWIRED_BASELINE entry {key} is wired now — delete the entry. The "
                "baseline only shrinks."
            )
    return failures


def _names_mentioned_beside_their_model(
    model_files: frozenset[Path] | set[Path],
    models: Iterable[str],
) -> dict[str, frozenset[str]]:
    """Per model class, the names referenced by non-model files that also NAME that class.

    The attribution is deliberately weak — same file, not same expression. A stronger rule
    (`Model.column`, or a `column=` inside a `Model(...)` call) would miss the ordinary
    shapes real code uses: a SELECT built from a mapped attribute imported under an alias,
    a dict comprehension over `__table__.columns`, a raw-SQL string naming the table. Weak
    and honest beats strong and wrong here, because the consequence of a miss is a stale
    exemption and the consequence of a false hit is deleting a live deferral.
    """
    wanted = tuple(models)
    per_model: dict[str, set[str]] = {}
    for root in SCAN_ROOTS:
        for path in _python_files(root):
            if path in model_files:
                continue
            try:
                source = path.read_text(encoding="utf-8")
            except OSError:
                continue
            names = _referenced_names(path)
            for model in wanted:
                if model in source:
                    per_model.setdefault(model, set()).update(names)
    return {model: frozenset(names) for model, names in per_model.items()}


# --- gate ---------------------------------------------------------------------


def main() -> int:
    sections = (
        ("this check cannot see its own subject", blind_spots()),
        ("routers nothing mounts", unmounted_routers()),
        ("migrations no head reaches", unreachable_migrations()),
        ("columns no code touches", unwired_columns()),
        ("baseline entries that no longer hold", stale_baseline()),
        ("alarm stages nothing can emit", unemittable_alarm_stages()),
    )
    failed = False
    for title, offenders in sections:
        if offenders:
            failed = True
            print(f"WIRING: FAIL — {title}")
            for offender in offenders:
                print(f"  - {offender}")
    if failed:
        print(
            "\nCLAUDE.md: leave no half-wired feature. Finish the seam, or — for a "
            "deliberate deferral — record it in this script's registry WITH the reason "
            "and what closes it."
        )
        return 1

    print(
        f"WIRING: OK ({len(declared_routers())} routers all mounted, "
        f"1 migration head, {len(UNWIRED_BASELINE)} deferred columns recorded, "
        f"{len(declared_alarm_stages())} alarm stages all emittable)"
    )
    return 0


# Research note (2026-08, before writing any of the above), so the next reader inherits
# the evidence and not just the conclusion:
#
# * `vulture` — the standard Python dead-code finder. Rejected as the mechanism: it
#   answers "is this symbol referenced anywhere", and on framework code that is a
#   false-positive machine — it flags Pydantic model fields (102 of them in FastAPI's
#   own repo) because a field is serialized, never called, and it cannot know that a
#   mounted `@router.get` is alive while an unmounted one is not. Its own answer to
#   this is a whitelist file that simulates usage, i.e. exactly the exemption treadmill
#   the design constraint here forbids. (github.com/jendrikseipp/vulture;
#   dev.to/duriantaco "Python Dead Code: I Scanned Flask, FastAPI and 7 Other Repos")
# * `ruff` — F401/F841/F811 only ever see one file at a time; unused-import is a
#   different question from unreachable-registration. Already a CI gate here, and it
#   would not have caught one of the four instances. (docs.astral.sh/ruff/rules)
# * `deadcode`, `deptry` — same shape as vulture (globally unused symbols) and unused
#   dependencies respectively; neither knows what a live route table is.
# * `import-linter` — already in `make guardrails` for hard rule 2. It constrains which
#   modules may import which, and an unmounted router breaks no import contract: the
#   module is imported by nothing, which is legal and invisible. Also cannot see
#   `apps/voice-runtime` at all (grimp walks packages; D-18's directory is hyphenated),
#   which is why the router scan above handles that directory itself.
# * alembic's `ScriptDirectory.get_heads()` — ADOPTED rather than re-implemented, per
#   the documented single-head-in-CI recipe. Parsing `down_revision` by hand would be a
#   second implementation of the revision map that can disagree with the real one.
#
# The departure from all of the above is the same one in each case: this file does not
# ask whether a symbol is referenced. It asks whether a declaration appears in the
# REGISTRY that gives it effect — the app's route table, alembic's revision map, the
# set of names any executable line mentions. That is what makes a whitelist unnecessary
# for the shapes it does check, and it is why it declines to check the shapes where no
# such registry exists (enum members, read-vs-write).

if __name__ == "__main__":
    sys.exit(main())
