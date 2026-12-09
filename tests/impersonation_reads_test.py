"""A read must not require a permission that read-only impersonation refuses.

D-22 makes "view as client" read-only by refusing every permission in
`MUTATING_PERMISSIONS`, which is right. The bug that keeps recurring is on the other
side of that rule: a GET endpoint declared with a MUTATING permission is invisible to
the support person looking at the client's screen — and it is invisible in exactly the
moment support is needed, because the views that explain a refusal (why is the launch
button disabled, did my form reach you, did the webhook reach my CRM) are the ones that
kept getting gated on the permission to ACT rather than the permission to LOOK.

This has now been found three times in three different modules — the KB approval queue
(`kb:write` on a read), the callback-eligibility check and the integration views. Three
occurrences of one mistake is not three mistakes; it is a missing rule. So this file
asserts the RULE over the whole route table rather than the three instances, and a new
GET that repeats it fails here on the day it is written.
"""

from __future__ import annotations

from apps.api.core.rbac import MUTATING_PERMISSIONS, iter_api_routes, withheld_from_view_as
from apps.api.main import app

# GETs that legitimately require a mutating permission, each with the reason it is not
# an instance of the bug. The test asserts these are STILL exempt-worthy by requiring
# every entry to actually exist — a stale exemption for a deleted route is how an
# allowlist quietly becomes a hole.
#
# The common thread: these are admin-CONSOLE surfaces, reached with an admin token and
# no `X-Impersonate-Org` header. Impersonation never touches them, so gating them on a
# mutating permission costs nobody a view.
ADMIN_CONSOLE_GETS: dict[str, str] = {
    # The engine switch and the numbers around it (D-1097): the platform's own, spanning clients.
    # No client screen shows any of it; a client's own numbers are under /v1/numbers, org:read.
    "/v1/admin/numbers/accounts": "the platform's own accounts that can hold numbers",
    "/v1/admin/numbers/accounts/{engine}/held": (
        "numbers one of those accounts holds and no client has"
    ),
    "/v1/ops/engine-switch": "which engine is in use and how far a switch has got",
    "/v1/ops/engine-switch/preview": "what a switch would move, across every client",
    "/v1/ops/engine-switch/numbers": "numbers still to replace after a switch, across clients",
    "/v1/ops/engine-setup/{engine}/voices": "one engine's voices in the platform catalogue",
    "/v1/ops/engine-setup/{engine}/voices/sample": "one of those voices, on our own key",
    "/v1/ops/engine-setup/{engine}/agents": "the agents on one engine, across clients",
    "/v1/ops/engine-setup/{engine}/left": "what our records still hold on an engine that closed",
    "/v1/ops/vendor-deletions": ("deletions an operator asks a vendor for by hand, across clients"),
    # Founder, 9 Dec 2026: the operator's board of every client's new number (D-1117). A client's
    # own journey is GET /v1/new-number, org:read.
    "/v1/admin/new-numbers": "every client on its way to a number of its own",
    "/v1/admin/new-numbers/{tenant_id}": "one client's number journey, read by an operator",
    "/v1/ops/call-mistakes/speech-heals": (
        "every client's speech habits the healer fixed: the same operator board as "
        "/v1/ops/call-mistakes"
    ),
    "/v1/admin/tenants/{tenant_id}/agents/{agent_id}/prompt/layers": (
        "the operator's layer-by-layer view of what an agent is told, with the engine's "
        "limit and drift verdict: an admin console read under the tenant's own session, "
        "never reached through impersonation"
    ),
    "/v1/admin/tenants/{tenant_id}/agents/{agent_id}/turn-detection": (
        "the operator's per-agent turn detection override (D-901), set from the admin "
        "agent page and never shown to a client, so never reached through impersonation"
    ),
    "/v1/admin/announcements": (
        "the operator's composer list of announcements to clients (D-869); a client reads "
        "its own through GET /v1/announcements, which is org:read"
    ),
    "/v1/ops/reply-speed-by-language": (
        "the fleet's reply speed by language (D-944): an operator board across every "
        "client, superadmin-only like /v1/ops/reply-times; a client sees only its own "
        "through GET /v1/analytics/reply-speed"
    ),
    "/v1/ops/engine-health": (
        "the operator's view of the platform-wide dial hold and the engine's failure run: a "
        "platform record, never a client view; the client's own is GET /v1/phone-service, "
        "which is org:read"
    ),
    "/v1/ops/engine-model-bands": (
        "whether each of the voice platform's models costs extra (D-750): a platform "
        "record an operator keeps, never a client view"
    ),
    "/v1/admin/forwarding/tenants/{tenant_id}": (
        "the operator's view of one client's forwarded numbers (D-746); the client's own is "
        "GET /v1/forwarding, which is org:read"
    ),
    "/v1/ops/voice-lines": (
        "what our own call loop says when a call goes wrong (D-1119), written by the founder on "
        "Ops > Call lines: platform-wide, never a client screen"
    ),
    "/v1/ops/spoken-style": (
        "the platform's spoken-style table under the founder's review (D-744): how agents "
        "speak each language, platform-wide, never a client screen"
    ),
    **dict.fromkeys(
        ("/v1/ops/call-words", "/v1/ops/call-words/{key}"),
        "the words the platform's call checks listen for (G-C2), edited by the founder "
        "on Ops > Call words: platform-wide, never a client screen",
    ),
    "/v1/admin/tenants/{tenant_id}/agents/{agent_id}/knowledge": (
        "what one agent holds on the voice platform, including documents we did not send "
        "(D-868): the operator's door for an account they are not impersonating. The client's "
        "own knowledge is GET /v1/kb/sources, which is org:read"
    ),
    # The blind voice comparison (D-946): platform tables of our own and our own keys,
    # admin console only. No client screen shows any of it.
    "/v1/ops/call-mistakes": (
        "the fleet-wide count of mistakes on real calls (D-949), read through the admin "
        "directory session on the operator's console, never through impersonation"
    ),
    "/v1/ops/call-mistakes/fixes": (
        "every client's script fixes for those mistakes (D-985), the same operator board; "
        "a client sees its own agent's through GET /v1/agents/{agent_id}/call-mistakes"
    ),
    "/v1/ops/voice-comparison/setup": "the comparison's set-up state (D-946), admin console only",
    "/v1/ops/voice-comparison/voices": "the comparison's candidate voices (D-946), admin only",
    "/v1/ops/voice-comparison/sentences": "the comparison's test sentences (D-946), admin only",
    "/v1/ops/voice-comparison/rounds": "the comparison's rounds (D-946), admin console only",
    "/v1/ops/voice-comparison/rounds/{round_id}": "one blind round (D-946), admin console only",
    "/v1/ops/voice-comparison/rounds/{round_id}/summary": (
        "a finished round's reveal (D-946), admin console only"
    ),
    "/v1/ops/voice-comparison/rounds/{round_id}/export": (
        "a finished round's CSV (D-946), admin console only"
    ),
    "/v1/ops/voice-comparison/trials/{trial_id}/audio": (
        "one side of one pair, spoken on our own key (D-946), admin console only"
    ),
    "/v1/ops/spoken-style/{language}": (
        "one language of the platform's spoken-style review (D-744), entry by entry: an "
        "operator screen, never a client view"
    ),
    "/v1/ops/live-apply": (
        "platform-wide passes that put an ops console setting on live agents (D-720): an "
        "operator screen, not a client view"
    ),
    "/v1/ops/voices/hosted/agents": (
        "every client's agents on one platform voice (D-721): the operator's catalogue "
        "drawer, spanning clients, never a client screen"
    ),
    "/v1/ops/voices/hosted/clone-consent/document": (
        "the signed consent behind a staff-made voice clone (D-721): platform evidence, "
        "not client data"
    ),
    "/v1/ops/trial-number": (
        "the platform's shared free-trial number and the numbers that may be it (D-697): a "
        "platform setting, not a client's view; nothing about it is a client screen"
    ),
    "/v1/admin/engine-workspaces/tenants/{tenant_id}": (
        "the operator's view of one client's voice workspace (D-693); the client's own is "
        "GET /v1/numbers/own/status, which is org:read"
    ),
    "/v1/admin/engine-workspaces/tenants/{tenant_id}/numbers/cities": (
        "the operator's purchase on a client's behalf (D-693); the client's own is "
        "GET /v1/numbers/own/cities, which is org:read"
    ),
    "/v1/admin/engine-workspaces/tenants/{tenant_id}/numbers/available": (
        "the operator's search showing OUR cost beside the client's price (D-693); the "
        "client's own is GET /v1/numbers/own/available, which is org:read"
    ),
    "/v1/admin/engine-workspaces/summary": (
        "the cross-client ops summary of voice workspaces and plan headroom (D-693) — "
        "admin console, never impersonated"
    ),
    "/v1/admin/kyc/reviews": (
        "the cross-client KYC review queue (D-692) — admin console, never impersonated"
    ),
    "/v1/admin/tenants/{tenant_id}/kyc": (
        "the operator's review of one client's KYC files and pledge (D-692); the client's "
        "own view is GET /v1/compliance/kyc, which is org:read"
    ),
    "/v1/admin/tenants/{tenant_id}/kyc/documents/{document_id}": (
        "the operator's decrypted download of one KYC file for review (D-692) — admin "
        "console only; a client never downloads its stored files back"
    ),
    "/v1/admin/numbers/engine/business-details": (
        "the platform account's business-details application on the voice platform "
        "(D-691) — admin console, platform-wide, never impersonated"
    ),
    "/v1/ops/voices/hosted": (
        "the platform's hosted voice catalogue and its curation (D-687) — admin console, "
        "platform-wide, never impersonated"
    ),
    "/v1/ops/voices/hosted/preview": (
        "the operator's player for any hosted voice's stored preview (D-687) — admin "
        "console, platform-wide, never impersonated"
    ),
    "/v1/ops/voices/studio-voices": (
        "whether our Cartesia key is on in the voice platform workspace (D-688) — admin "
        "console, platform-wide, never impersonated"
    ),
    "/v1/ops/voices/own-model": (
        "whether our Google key can answer calls and which client workspaces hold it (D-764) "
        "— admin console, platform-wide, never impersonated"
    ),
    "/v1/ops/voices/own-model/cache-shares": (
        "how much of each listed own-model call's input was cached (D-839) — the admin "
        "Spend screen's call list, read from the admin console, never impersonated"
    ),
    "/v1/ops/in-call-data-use": (
        "the operator's attestation about callers' speech on our own model (D-839) — "
        "superadmin ops surface on platform:config, as /v1/ops/dashboard-data-use is"
    ),
    "/v1/copilot/consent": (
        "whether Pip is on for the account and whether the reader may switch it (D-839); "
        "the client realm's `requires` refuses a view-as session outright, as it does "
        "`POST /v1/copilot/consent`, because only the owner signed in as themselves may "
        "turn Pip on or off, and an operator viewing the account has no Pip to read"
    ),
    "/v1/admin/tenants": "the client directory — admin console, never impersonated",
    "/v1/admin/whatsapp": (
        "every client's WhatsApp accounts against Meta's weekly onboarding limit (D-784): an "
        "operator screen spanning clients; the client's own is GET /v1/whatsapp, org:read"
    ),
    "/v1/admin/number-pricing": (
        "the operator's own attested rupee price for a number the carrier supplies — a "
        "PLATFORM fact about our cost and margin, not a view of any client's account, so "
        "there is no client screen for impersonation to mirror. A client buys its numbers "
        "in its own workspace (D-693) and sees no catalogue price of ours, so a view-as "
        "session has nothing of the client's to look at here"
    ),
    "/v1/ops/kb-orphans": (
        "the VOICE PLATFORM ACCOUNT's own knowledge objects, crossed against every claim "
        "we hold — one shared vendor account across all tenants, so the answer is not any "
        "one client's view and there is no client screen for impersonation to mirror. A "
        "`tenant_id` appears on a row only where a claim of ours attributes an object, "
        "which is what tells an operator whose document they are about to decide about; "
        "it is an id and nothing from any call. The client-realm view of their own "
        "knowledge is `GET /v1/kb/sources`, which is `org:read` and fully reachable in a "
        "view-as session"
    ),
    "/v1/admin/tenants/{tenant_id}": "one client's admin record, same surface",
    "/v1/admin/tenants/{tenant_id}/invoice": "an ops document about a client, not a client view",
    "/v1/admin/tenants/{tenant_id}/credits": "the credit ledger as ops reads it",
    "/v1/admin/tenants/{tenant_id}/agents/{agent_id}/prompt": "prompt history, admin only",
    "/v1/admin/organizations/{org_id}/llm-defaults": (
        "which language model one client's agents run — admin console, and the ONE case "
        "in this table where the client's own view of the same fact is fully reachable "
        "through impersonation. `GET /v1/organization/llm-defaults` is `org:read`, which "
        "D-22 admits, so a support person in a view-as session sees exactly the screen "
        "the client is looking at. This path is the operator's door to the same resource "
        "for an account they are NOT impersonating — named in the path, entered with an "
        "admin token — so hiding it from impersonation costs a support person nothing "
        "(D-454)"
    ),
    "/v1/admin/operators": (
        "the operator allowlist — who may use the console at all. `admin:operators` is "
        "superadmin-only and is in MUTATING_PERMISSIONS, so a view-as session cannot "
        "reach it; that is correct rather than a cost, because this list has no "
        "client-realm counterpart at all. A support person inside a client's account is "
        "looking at that client's screens, and none of them names a Calevate operator."
    ),
    "/v1/admin/tenants/{tenant_id}/agents/{agent_id}/call-handling": (
        "one agent's pause before replying and hang-up (D-751), the operator's door for an "
        "account they are not impersonating; the client's own `GET /v1/agents/{agent_id}/"
        "call-handling` is `agents:read`, which a view-as session holds"
    ),
    "/v1/admin/tenants/{tenant_id}/agents/{agent_id}/voice-tuning": (
        "how a Studio voice sounds on one agent (D-767), operators only: the client realm has "
        "no screen or route showing it, so a view-as session has nothing to read"
    ),
    "/v1/admin/tenants/{tenant_id}/agents/{agent_id}/reply-length": (
        "the longest reply one agent may give (D-769), operators only: the client realm has "
        "no screen or route showing it, so a view-as session has nothing to read"
    ),
    "/v1/admin/organizations/{org_id}/call-handling": (
        "the account's call handling defaults (D-751), the operator's door; the client's "
        "own `GET /v1/organization/call-handling` is `org:read` (the `llm-defaults` case)"
    ),
    "/v1/admin/organizations/{org_id}/call-lines": (
        "how many calls one client may have at once (F7), a commercial decision the operator "
        "makes about the client; the client realm has no screen or route showing it, so a "
        "view-as session has nothing of the client's to look at here"
    ),
    "/v1/admin/numbers/available": (
        "the voice platform's own for-sale inventory (D-537) — an ops purchasing screen, "
        "and the one list that is not about any client at all: it is what OUR vendor "
        "account could buy, priced in the vendor's USD. There is no client-realm "
        "counterpart to be looking at alongside it — the client-realm numbers route is "
        "`GET /v1/campaigns/numbers` (what the client holds) — so a view-as session never "
        "reaches this and loses nothing by not reaching it"
    ),
    "/v1/admin/numbers/tenants/{tenant_id}": (
        "what each of one client's numbers COSTS US (D-537) — `monthly_rental_usd` is "
        "our supplier cost basis, the same class of fact as /v1/ops/model-prices and "
        "/v1/ops/fx-rate, and it is not a view of a client's own screen. It is entered "
        "with an admin token for an account named in the path and it WRITES an "
        "`admin_tenant_read` row for that reason (SEC-COMP §5, D-482 L-1); an "
        "impersonated session is a client dashboard, which has no screen showing what "
        "Calevate pays a vendor"
    ),
    "/v1/admin/numbers/tenants/{tenant_id}/engine": (
        "the numbers held in the voice platform's OWN console (D-678) and the console steps "
        "an operator takes there to rent and attach one — an operator's setup screen for "
        "an account named in the path, which writes an `admin_tenant_read` row. A client "
        "has no screen for it: renting and attaching happen in a vendor console only an "
        "operator holds"
    ),
    "/v1/ops/engine-minute-prices": (
        "the per-minute rate OUR account pays a voice platform that reports no call cost "
        "(D-678) — our supplier cost basis, the same class of fact as /v1/ops/model-prices, "
        "and not a view of any client's screen"
    ),
    "/v1/ops/rate-card": (
        "the twelve cells of the self-serve card with OUR cost floor and OUR margin beside "
        "each rate (D-547) — the same class of fact as /v1/ops/model-prices, and the half a "
        "client must never see. What they DO see is `GET /v1/public/rate-card`, which is "
        "unauthenticated and carries the rates alone; an impersonated session is a client "
        "dashboard and has no screen showing what a minute costs Calevate"
    ),
    "/v1/ops/maintenance": (
        "the maintenance board (D-544) — the open window, what its drain is still waiting "
        "for, and the recent history. An OPS screen and not a client view: the numbers on "
        "it are cross-tenant (how many calls the whole platform is still holding) and the "
        "controls beside them take the platform away from every client at once. A client "
        "in a view-as session is looking at their own dashboard, and their view of the "
        "same fact is a different route entirely — `GET /v1/maintenance` is `org:read`, "
        "which D-22 admits, so a support person inside an account sees exactly the banner "
        "the client sees. Nothing is lost by hiding this one from impersonation."
    ),
    "/v1/copilot/uploads/{file_id}/content": (
        "ONE PERSON'S file attached to Pip (D-781), served only to the person who uploaded "
        "it: the row is matched on `principal.user_id`, which inside a D-22 view-as session "
        "is the operator's `admin_users.id` and can never match `copilot_uploads.user_id` "
        "(a foreign key to `users`). An impersonated read is a 404 under any permission, so "
        "a read permission would expose nothing and `copilot:use` hides nothing support "
        "could see."
    ),
    "/v1/copilot/conversation": (
        "ONE PERSON'S conversation with the assistant (D-540), and the exemption rests on "
        "a fact about the KEY rather than on a judgement about support. This route is "
        "scoped on `principal.user_id`, and inside a D-22 view-as session that value is "
        "the OPERATOR'S `admin_users.id` (`core/auth.py`: the impersonated principal "
        "carries `user_id=admin_id` with the client's `tenant_id`). "
        "`copilot_conversation_turns.user_id` is a foreign key to `users`, so an admin id "
        "can never appear in it: an impersonated read returns an EMPTY page whatever "
        "permission guards it. Giving this a read permission would therefore buy a "
        "support person nothing — the same empty page, one round trip later — because "
        "the thing they would want to see is keyed on a person they are not. What a "
        "support person can see of an assistant answer is what has always been "
        "reviewable: the `copilot.ask` audit row, which names the screen, the spend and "
        "any change the answer made. The turns themselves are the client's own chat, they "
        "are cleared when that client's last session ends, and no screen in either "
        "console has ever displayed another person's"
    ),
    "/v1/admin/copilot/conversation": (
        "the OPERATOR'S own conversation with the admin assistant (D-540) — the same "
        "shape as the entry above and a shorter argument: it is keyed on the operator "
        "asking, it is an admin-console surface with no client-realm counterpart at all, "
        "and a client dashboard has no screen showing an operator's notes to themselves"
    ),
    # D-694. ONE PERSON'S record of what the assistant did, its Approvals inbox and its
    # background jobs — the `/v1/copilot/conversation` argument exactly: every read is
    # scoped on `principal.client_user_id`, which is None for an operator, so an
    # impersonated read has no person to read for and a read permission would buy nothing.
    # What support can see is the `audit_log` row each action writes.
    "/v1/copilot/actions": (
        "one PERSON'S assistant activity log (D-694), scoped on the client user id an "
        "impersonating operator does not have — the conversation entry's argument"
    ),
    "/v1/copilot/approvals": (
        "one PERSON'S Approvals inbox (D-694), scoped on the client user id an "
        "impersonating operator does not have — the conversation entry's argument"
    ),
    "/v1/copilot/jobs": (
        "one PERSON'S background assistant jobs (D-694), scoped on the client user id an "
        "impersonating operator does not have — the conversation entry's argument"
    ),
    "/v1/copilot/jobs/{job_id}": (
        "one PERSON'S background assistant job (D-694), scoped on the client user id an "
        "impersonating operator does not have — the conversation entry's argument"
    ),
    "/v1/copilot/jobs/{job_id}/events": (
        "the same job as a stream (D-694), scoped the same way as the entry above"
    ),
    "/v1/copilot/approvals/{action_id}/preview": (
        "a re-plan of one PERSON'S waiting approval (D-694), scoped on the client user id "
        "an impersonating operator does not have — the conversation entry's argument"
    ),
    "/v1/copilot/routines": (
        "one PERSON'S assistant routines (D-694), which run as that person and are scoped "
        "on the client user id an impersonating operator does not have"
    ),
    "/v1/copilot/routines/{routine_id}/runs": (
        "one PERSON'S routine run history (D-694), scoped the same way as the entry above"
    ),
    "/v1/copilot/plans": (
        "one PERSON'S assistant plans (D-893), read by `plans.recent_plans` on the "
        "client user id an impersonating operator does not have — the approvals entry's argument"
    ),
    "/v1/copilot/plans/{plan_id}": (
        "one PERSON'S plan (D-893): `plans.plan_of` refuses a plan whose user is not the caller"
    ),
    "/v1/copilot/plans/{plan_id}/targets": (
        "the targets of one PERSON'S plan (D-893), scoped the same way as the entry above"
    ),
    "/v1/admin/copilot/actions": (
        "the OPERATOR'S own admin-assistant activity log (D-694) — keyed on the operator "
        "asking, an admin-console surface with no client-realm counterpart"
    ),
    "/v1/ops/platform": "the platform switches — superadmin surface",
    "/v1/ops/healer": (
        "the auto-healer's playbooks, kill switches and paging channels (D-701) — admin "
        "console, platform-wide, never impersonated"
    ),
    "/v1/ops/healer/incidents": (
        "every healer incident across every client (D-701); a client's own view is "
        "GET /v1/healer/incidents, which is org:read"
    ),
    "/v1/ops/healer/actions": (
        "the healer's cross-client ledger (D-701) — admin console, never impersonated"
    ),
    "/v1/ops/audit/verify": "the audit chain check — superadmin surface",
    "/v1/ops/alerts": (
        "the platform's own alarm board (D-591) — superadmin surface, and the one list in "
        "this table that is not about a client even in principle: `platform_alerts` "
        "carries no `tenant_id` at all, because an alarm is about THIS PLATFORM'S "
        "machinery (a backup chain, an outbox dispatcher, a vendor's FX feed) and a great "
        "many of them fire with no tenant in scope to write down. So there is no "
        "client-realm counterpart for a support person to be looking at alongside it, and "
        "a view-as session loses nothing by never reaching it. The same argument as "
        "/v1/ops/reply-times below, one step stronger: that board at least aggregates "
        "tenants' calls, and this one has no tenant axis to aggregate."
    ),
    "/v1/ops/copilot-quality": (
        "Pip's success scores across every client (D-937) — admin console, cross-client: "
        "counts, tool names and answer ids, never a conversation. It is not a view of any "
        "one client, and the answers it names are reviewed through their own audited paths."
    ),
    "/v1/ops/reply-times": (
        "reply times across every client (D-770) — admin console, cross-client. It ranks "
        "clients and agents against each other, so it is not a view of any one client; "
        "a support person opens one listed call through view-as, which is that client's "
        "own call screen."
    ),
    "/v1/ops/secrets": (
        "installed credentials — superadmin surface, and the one list a view-as session "
        "must never reach. It returns no plaintext at all, so hiding it from "
        "impersonation costs a support person nothing"
    ),
    "/v1/ops/secrets/kek": (
        "key-management state — superadmin surface, and it names no credential at all: "
        "a KEK fingerprint and two counts"
    ),
    "/v1/ops/dnc/global": (
        "the platform-wide suppression list — superadmin surface, and nothing a client "
        "screen depends on: a global entry already appears in the client's own "
        "`GET /v1/dnc` (in full since D-436, `removable: false`), which is what a "
        "view-as session sees. This is the ops view of what we refuse to dial for EVERY "
        "tenant"
    ),
    "/v1/ops/config": (
        "platform configuration — superadmin surface, and the one thing a view-as "
        "session has no business seeing: it is OUR deployment's settings, not the "
        "client's. Nothing on a client screen depends on it"
    ),
    "/v1/ops/config-sources/thinnest-workspace": (
        "our own ThinnestAI workspace, read live so the operator picks it rather than "
        "typing it into the platform configuration — a platform setting, not a client view"
    ),
    "/v1/ops/model-prices": (
        "the founder's attested per-model prices (D-459) — superadmin ops surface, "
        "gated on platform:config for the same reason /v1/ops/config is. A view-as "
        "session is on a CLIENT dashboard, never the ops console, so it is never "
        "reached through impersonation; and a price is OUR cost basis, not the "
        "client's to see"
    ),
    "/v1/ops/inr-llm-prices": (
        "the attested prices of the rupee-billed platform models (Sarvam) — superadmin ops "
        "surface, gated on platform:config for /v1/ops/model-prices' reason. It is OUR "
        "supplier cost basis and is never reached from a client dashboard"
    ),
    "/v1/ops/dashboard-data-use": (
        "which LLM legs the in-app assistant may run on, and the operator attestation "
        "behind each (D-477) — superadmin ops surface, gated on platform:config for the "
        "same reason /v1/ops/model-prices is. A view-as session is on a CLIENT dashboard, "
        "never the ops console. Note what a client DOES see of this fact and where: when "
        "their own model cannot serve the assistant they are told so in their own terms "
        "by the answer's disclosure and by `assist_unavailable`'s client remediation, "
        "which is the whole of what is theirs to know — the vendor account, the tier and "
        "the ground behind it are OURS"
    ),
    "/v1/ops/fx-rate": (
        "the USD/INR rate vendor costs are converted at, and how fresh it is (D-475) — "
        "superadmin ops surface, gated on platform:config for /v1/ops/model-prices' "
        "reason and never reached from a client dashboard. It is the same class of fact "
        "as the price above: OUR cost basis and OUR feed's health, not a view of any one "
        "client. What a client sees of this number is the rupee amount on their own "
        "invoice, which is already fully reachable through impersonation"
    ),
    "/v1/ops/tts-prices/plan-fees": (
        "the monthly voice-vendor plan fee the operator attested (PLAN-CREDIT-LOTS §12, "
        "Phase D.3) — gated on platform:config for /v1/ops/model-prices' reason. It is OUR "
        "supplier cost and has no client-realm counterpart: a client dashboard never shows "
        "what Calevate pays a vendor, so a view-as session loses nothing by not reaching it"
    ),
}


def _get_routes() -> list[tuple[str, str]]:
    """(path, declared permission) for every GET-only route that declares one."""
    found: list[tuple[str, str]] = []
    for route in iter_api_routes(app):
        if route.methods != {"GET"} and route.methods != {"GET", "HEAD"}:
            continue
        declared = (route.openapi_extra or {}).get("x-calevate-permission")
        if isinstance(declared, str):
            found.append((route.path, declared))
    return found


def test_no_read_is_gated_on_a_permission_impersonation_refuses() -> None:
    """Asked through `rbac.withheld_from_view_as`, the one predicate `requires()` spends.

    It used to ask `permission in MUTATING_PERMISSIONS`, which was the same question until
    D-587 made `org:manage`, `agents:write`, `leads:write`, `leads:dispatch` and `kb:write`
    exercisable in a view-as session. A GET on one of those is now readable by support, so
    it is not an instance of the bug; a GET on a still-WITHHELD permission is.
    """
    offenders = [
        (path, permission)
        for path, permission in _get_routes()
        if permission in MUTATING_PERMISSIONS
        and withheld_from_view_as(permission) is not None  # type: ignore[arg-type]
        and path not in ADMIN_CONSOLE_GETS
    ]
    assert not offenders, (
        "These GETs require a MUTATING permission, so D-22 hides them from read-only "
        "impersonation — support cannot see what the client is looking at: "
        f"{offenders}. Use the matching read permission (leads:read / org:read / "
        "agents:read), or add the path to ADMIN_CONSOLE_GETS with the reason it is "
        "never reached through impersonation."
    )


def test_every_admin_console_exemption_still_names_a_real_route() -> None:
    """A stale exemption is how an allowlist becomes a hole: the path gets renamed, the
    entry stays, and the next route to land on that path inherits a pass it never
    earned."""
    live = {path for path, _ in _get_routes()}
    stale = sorted(set(ADMIN_CONSOLE_GETS) - live)
    assert not stale, f"ADMIN_CONSOLE_GETS names routes that no longer exist: {stale}"


def test_the_views_that_explain_a_refusal_are_readable() -> None:
    """The three that were actually broken, pinned by name.

    The rule test above would catch a regression on any of them, but these three are
    worth naming: each is the view a client or a support person opens precisely when
    something has already gone wrong, which is the worst possible moment to answer with
    a 403.
    """
    permissions = dict(_get_routes())
    for path in (
        "/v1/calls/{call_id}/callback",
        "/v1/lead-sources/activity",
        "/v1/integrations/deliveries",
        # The fourth: it EXISTS to explain a disabled launch button, and it used to
        # demand the permission to place calls in order to say why you cannot.
        "/v1/campaigns/{campaign_id}/launch-check",
    ):
        assert path in permissions, f"{path} is missing — did it move?"
        assert permissions[path] not in MUTATING_PERMISSIONS, (
            f"{path} explains why something is blocked; it must be readable by someone "
            "who may only look."
        )


def test_the_launch_check_preview_is_readable_without_the_power_to_dial() -> None:
    """`GET /v1/campaigns/{id}/launch-check` now asks for `leads:read`, while
    `POST /launch` keeps `leads:dispatch`.

    That split is the rule in one endpoint pair: reading why you cannot dial is not the
    authority to dial. It was carried here as a strict xfail until the permission swap
    landed; the path is now inside the rule test above and named in the list of
    refusal-explaining views, so nothing about it depends on an exemption.
    """
    permissions = dict(_get_routes())
    launch_check = "/v1/campaigns/{campaign_id}/launch-check"
    assert permissions[launch_check] == "leads:read", permissions[launch_check]
    assert launch_check not in ADMIN_CONSOLE_GETS, "it is a client view, not an ops one"
