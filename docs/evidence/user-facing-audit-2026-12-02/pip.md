# Pip's answers to business owners: non-user-facing content (2 Dec 2026, D-1092)

Scope: the client-realm copilot (Pip in `app.calevate.tech`). The admin console's Pip may
show ids to an operator and is out of scope. Founder report: an owner asked about the
campaign "RytuKhata - Existing Customers app usage" and was shown `[lead_id <uuid>]` twice,
the stage keys "hot"/"interested", no answer to "why calls did not connect", caller
questions that read like the campaign's script, and two "Umesh" leads that look like the
owner's own test calls.

## How text reaches the owner

1. Read tools (`apps/api/copilot/tools.py`, `console_reads.py`, `agent_reads.py`,
   `knowledge_reads.py`, `diagnostics.py`, `call_actions.py`) return plain text to the
   model. The model repeats what is in them.
2. The model's answer streams through `service._run_guarded`: `identity.IdentityEgress`
   (vendor-identity sentences), and now `owner_egress.OwnerEgress` on the client realm.
3. The web renders it with `apps/web/src/components/copilot/answerText.tsx`: bold, bullets,
   steps, inline code. No links by design (a model must not put a destination in front of a
   client); rows a step can open are offered beside the answer by `step_results`, which
   carry the href. So an id in prose has no reader at all.

## The map

| Class | Where it comes from | Example | Fix |
|---|---|---|---|
| Id markers `[x_id <uuid>]` | Every lookup that the model may chain from: `tools._lead_line`, `_calls_recent`, `_campaigns_list`; `console_reads` lead/call/campaign detail, calls_live, callbacks, holds, numbers, lines, sources, endpoints, connections; `agent_reads` team contacts, actions; `call_actions` templates. 22 marker kinds (`lead_id`, `call_id`, `campaign_id`, `agent_id`, `hold_id`, `callback_id`, `follow_up_id`, `question_key`, ...). | `[lead_id 01a1a686-…]` | Kept in tool results (the model needs them to chain), removed from the answer by `OwnerEgress`; the prompt already forbids ids (`PLAIN_WORDS_RULE`). |
| Kind + uuid, keyed uuid, bare uuid | `agent_reads` "(inbound_line <id>)", "(campaign <id>)", "[<kind> <id>]", "[<id>]"; `script_actions` "id <id>"; `id_kinds` "lead_id <id>"; `agent_reads` "suggestion <id>". | `(campaign 0190…)` | `OwnerEgress` removes the id and an emptied bracket. |
| Masked phone marker | `tools._clean` writes `[phone ••NN]` when Pip is not switched on. | `[phone ••43]` | Rewritten to "(number ending 43)". |
| Stage keys | `tools._lead_line` and the leads count lines printed `lead.status`; `console_reads._lead_detail`; the campaign read printed "interested N (M hot)". | `hot`, `interested` | Rendered by the business's own names (`crm.stage_labels`, D-1067) through `stage_name`; renamed stages carry one filter-only line so a narrower lookup still works. Step-result subtitles in the panel too. |
| Call/contact enum keys | Campaign read "People by outcome: no_answer 2, not_called 25"; call detail/calls_live `direction`, `status`, `outcome_tag`; callbacks `status`, `last_refusal_rule`; lead source `test_call`. | `no_answer`, `call_back_booked`, `outbound` | `copilot/owner_labels.py` (twins of `crm.export_words` and `CampaignResults.tsx` OUTCOME_WORDS); `OwnerEgress` turns any remaining snake_case word into words. |
| Gate rule keys | Campaign read "Cannot launch yet: rule: reason" and "Running but calling nobody: rule: reason". | `calling_hours: …` | The campaign read gives only the reason sentence. Other `rule: reason` pairs (`agent_actions`, `call_actions`, `console_actions`, `diagnostics`) are spelt as words by `OwnerEgress`. |
| Captured field keys | `console_reads._lead_detail` listed `lead.data` keys. | `preferred_time` | The business's core labels (`tenancy.core_labels`), else the key in words. A per-agent field still reads by its key in words, not its own label (open: the label lives on the agent's extraction schema). |
| Ungrounded "what callers asked" | Campaign read had no caller evidence, so the model drew on the agent's script/purpose. | "Callers typically ask for help installing the app" | Campaign read now lists questions detected on its calls (`knowledge_gap_occurrences`, redacted) or says none were detected, and names the answered calls with a transcript, telling the model to read them before saying what callers asked. (A prompt line was measured and left out: the client prefix would be 17,798 tokens against its 17,750 budget, and the tool result says it where it is read.) |
| "Why calls did not connect" unanswered | Campaign read gave only per-person outcomes. | — | `results.unanswered_calls`: every unanswered call by how it ended (No answer, Busy, Voicemail, Did not connect) and calls never placed by the call page's sentence (D-842). |
| Test calls as follow-ups | `leads_search` rows did not say a lead came from a test call; the campaign read named no people. | two "Umesh" leads | Leads rows say "from the owner's own test call" (`source = test_call`); the campaign read's follow-up list reads only the campaign's own calls (a test call has no campaign) and marks a lead first made by a test call. |
| Inconsistent counts | "6 calls … 28 on the list, 25 not called" mixed calls and people without saying so. | — | The campaign read states people (`On the list: 28. Not called yet 25; tried 3 (…)`) and calls (`Calls placed: 6 in all (retries and call-backs included); answered 1 …; not answered 5: …`) separately. Both reconcile in the test. |
| Tool names, "the system", JSON | Prompt forbids (`PLAIN_WORDS_RULE`); `owner_words.MACHINE_WORDS` checks our own sentences and the live eval. | — | Unchanged; not rewritten at egress because "tool" and "function" are ordinary owner words too. |
| Provider and model names (D-679) | Identity egress replaces an identity claim naming a vendor; the prompt forbids naming providers. | — | Unchanged. A vendor named outside an identity claim is not rewritten (Google Sheets/Calendar are the owner's own connections). |

## What `OwnerEgress` does

`apps/api/copilot/owner_egress.py`, client realm only, after the identity filter, in
`service._run_guarded` (the one chokepoint for the dashboard route and background jobs).
It removes id markers, keyed/kind/bare uuids and brackets left empty, rewrites the masked
phone marker, and spells snake_case words as words. It holds 320 raw characters and never
cuts inside a match, so a marker split across fragments is removed whole. It logs
`copilot_owner_egress_rewrote` with a count only (hard rule 6).

## Not changed (other lanes or outside Pip)

- The admin console's Pip keeps ids.
- Agent-page, call-page and notification text belong to the sibling `ux/*` and `cq/*` lanes.
