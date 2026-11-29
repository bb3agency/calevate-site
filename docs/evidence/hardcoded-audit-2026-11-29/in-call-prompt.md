# Hardcoded assumptions in the in-call prompt layer (29 Nov 2026)

Area: the platform text every agent's call prompt carries. Files read:
`packages/shared/src/calevate_shared/engine.py` (`compose_engine_prompt`, HOW TO SPEAK,
`CALL_INSTRUCTIONS` / `SCREEN_CALL_INSTRUCTIONS`, BUSINESS FACTS, WHAT YOU CAN DO, START OF THE
CALL), `call_script.py` (the compiled leads), `opening_notices.py`, `spoken_style.py` /
`spoken_style.json`, `device_paths.py` / `.json`, and the prompt assembly in `apps/api/agents/`
(`call_rules.py`, `hot_facts.py`, `caller_help.py`, `give_callers_time.py`, `prompt_anatomy.py`,
`live_apply.py`, `starters.py`).

Method: the composed prompt was rendered for a retail receptionist, a retail outbound agent, an
English agent, a screen agent and a guided (step-by-step) agent, and every sentence was asked
"is this true of every business, every agent and every language that receives it?".

Counts: **found 14, fixed 10, left platform-wide 4** (each with its reason below).

No finding needed new storage. Every fix keys off configuration an agent already has: the screen
switch (`agents.caller_has_screen`, D-906), its script's own structure (step-by-step lists, step
outcomes, the words of its steps), its languages, and the device names its steps use. So there is
no migration, no new API field and no new screen; the owner already sets all of these.

## Fixed

| # | Where (before the fix) | What was hardcoded | Wrong for | Now driven by |
|---|---|---|---|---|
| 1 | `engine.py` `_STEPS_BULLET` in `VOICE_STYLE_GUIDANCE` and `EXAMPLE_LED_GUIDANCE` | "Steps? One action a turn, then stop; never "say when done" ... Waiting on what they see? Only their description moves on" said to every agent (`rytu_khata_campaign_2026_11_04_test` even pinned it "for every agent") | Every receptionist, booking, sales or follow-up agent: nobody is walked through anything | `engine.walks_callers_through(cfg)`: screen switch, a compiled step-by-step lead or step checks, actions held in an engine step, or steps whose words have the caller act on a device (`device_paths.depends_on_device`, which also reads a raw script). Other agents keep only the "Anything else?" sentence, which is about every call |
| 2 | `engine.py` `_UNCLEAR_BULLET` | 'Asked to repeat, or "what?" to a step? Say it shorter.' | Agents with no steps | Same signal: "Asked to repeat? Say it shorter." elsewhere |
| 3 | `engine.py` `STUCK_SEARCH` in `_knowledge_section` | "search ... if stuck on a step" in BUSINESS FACTS for every agent with facts in knowledge | Agents with no steps (a business question already triggers the search) | Same signal |
| 4 | `engine.py` `_how_to_speak`, `PROCEDURE_HEADER in script` | `SCREEN_PLACE_RULE` (never place a button) appended whenever the script had a `[STEP BY STEP]` header, which an example-led booking script has too | Example-led scripts with no walk-through | Same signal |
| 5 | `engine.py` `_knowledge_section` | "never a guess: ... a project, stock or availability ... what a product is" | Real-estate ("a project") and shop ("stock", "product") words in every business's guard list | Neutral items: "what is available", "what something is or how it is made"; a trade's own cautions already come from its starter (`verticals.json` `caution`) |
| 6 | `call_script.py` `_compile_v2`, `STEPS_LEAD` | `[STEP OUTCOMES] A step that needs them to look or do something ... They stop before the last step?` compiled into every script with two or more stages | Every multi-stage script that is not a walk-through (all eight starters) | `call_script.walks_through(script)`: a stage with a step-by-step list, or one whose own words have the person act on a device |
| 7 | `call_script.py` `_compile_v2`, example-led branch | `[STEP BY STEP] One action a turn ... Waits on a sight? "OK" is not it` over the example turns of any example-led script | Example-led booking or enquiry scripts | Same: the action lead only with `walks_through`; otherwise the example turns sit under the bare header |
| 8 | `engine.py` `SCREEN_STEP_REMINDER` and `screen_steps_bullet` | "You cannot touch their phone: say what they tap", "put the call on speaker", "naming what to tap" | A screen agent that guides a website or portal on a computer | `engine.screen_on_phone(cfg)`: the platforms the agent's steps name (`device_paths.json`, new `is_phone` flag). Only computers named: "click", no speaker line (`COMPUTER_SCREEN_CALL_INSTRUCTIONS`). Nothing named, or a phone named: today's wording |
| 9 | `engine.py` `_WRITTEN_FORM_BULLET` and `_SWITCH_RULE` | "Join a suffix, particle or vowel to its word as the language's print does" and "your language in English letters never switch" said to every agent | Agents that speak only Latin-script languages (English) | `engine._latin_only(cfg)`: the script of each of the agent's languages (`languages.find_language(...).script`); an unknown tag keeps the rules |
| 10 | `apps/api/agents/call_rules.py` facts judge and `SCRIPT_FLOW_RULE` | "price, stock, time, offer, place, project", "installed it", "installing it" as the examples every judge and script writer reads | Non-app, non-property businesses | Neutral examples ("what is available", "set it up") |

`apps/api/agents/prompt_anatomy.py` now marks HOW TO SPEAK and BUSINESS FACTS as layers whose
words follow the agent's settings, which they are. `apps/api/agents/live_apply.py` fingerprints
the computer-screen frame, so a change to it republishes live agents like the other frames.

## Deliberately left platform-wide

| # | Where | What | Why it stays |
|---|---|---|---|
| 11 | `engine.py` `_NUMBER_BULLETS` | "Under ten digits of a mobile", "a mobile five, a comma, five" | The Indian numbering plan: every client is an Indian business calling Indian mobiles. A legal/telecom constant, not a client's |
| 12 | `engine.py` `DEFAULT_PRIMARY_LANGUAGE = "te-IN"` | `AgentConfig`'s default language | A contract default only; every app path passes the agent's own language, and a new agent's language is the console's `default_agent_language`. Changing it moves no live prompt |
| 13 | `spoken_style.json` te-IN entry "English words in English letters ... call, app, time" | An example list naming "app" | A per-language json data file (out of scope by the brief); "app" there is an everyday loanword, not one client's |
| 14 | `apps/api/agents/call_rules.py` `PLACED_REASON_RULE` "(install, set up, fill in, open)" and `apps/api/agents/call_mistakes.needs_lookup` (stuck caller needs a lookup) | Task verbs named as examples to the opening writer; the lookup measurement counts a stuck caller on any agent | The verbs are kinds of task, not a trade, and the rule forbids naming the task in the opening for every business. The lookup measurement belongs to the call-checks area; a stuck caller of any business is still served by a lookup, so it is not wrong |

## What did not need fixing

The truthful-answer block, the confidentiality block and START OF THE CALL (hard rule 5, D-674,
D-971) are unchanged. WHAT YOU CAN DO, CALL_REASON_RULE, the call frame for non-screen agents, the
register lines (json, per language), amounts (per language, `spoken_style.amounts_rule`), the
spelled web address (per language), `hot_facts` (chosen per agent from its own knowledge and
calls) and the starters (per vertical, `verticals.json`) were already driven by the agent, its
language or its business.
