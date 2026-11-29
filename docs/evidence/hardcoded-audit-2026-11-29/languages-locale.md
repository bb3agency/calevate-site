# Hardcoded-assumption audit: languages and locale (29 Nov 2026)

Lane `dyn/languages-locale`, from release 0.7.4 (`859417903`). Line numbers are as of that
commit. Scope: language lists and defaults, `spoken_style.json` and the register lines,
transcript translation, summaries, number and date reading, STT/TTS language selection in the
adapter, web copy and pickers that assume Telugu or English, and extraction or headline text
that names a language.

Counts: **41 found, 18 fixed, 23 left** (deliberately platform-wide, correct as they stand, a
safe fallback, or blocked outside this repository; each says which).

## Which languages the platform offers today, and where that list lives

| Set | Languages | Where it is declared | Who reads it |
| --- | --- | --- | --- |
| Declared (capability) | 23: 11 conversational (both Sarvam legs), 12 heard only | `packages/shared/src/calevate_shared/languages.json` (rows, scripts, Unicode blocks, code-mix), loaded by `calevate_shared/languages.py` | every module that names, detects or filters a language |
| Offered to every client | Telugu, Hindi, English (India) | `calevate_shared/languages.OFFERED_LANGUAGE_IDS` | `offered_language_tags()` |
| Built, held back (D-855) | Tamil, Kannada, Malayalam, Marathi | `calevate_shared/languages.STAGED_LANGUAGE_IDS` + console switch `staged_agent_languages_enabled` + `agents/languages.STAGED_LANGUAGE_READINESS` | `built_language_tags()` |
| What one account may choose now | offered + staged switched on and ready (+ reviewed staged ones on test accounts) | `apps/api/agents/languages.client_language_tags(tenant)` | every client input (`OfferedLanguage`), the publish gate, `GET /v1/agents/languages`, every web picker (`useAgentLanguages`) |
| Where a new agent starts | business profile's first offered language, else the account's agents' main language, else console `default_agent_language` (Telugu) | `agents/languages.new_agent_language` | create path (`lifecycle.create_agent`) and every pre-filled web picker, through `GET /v1/agents/languages.new_agent_language` |
| What a new agent also replies in | business profile's languages, else platform default + English | `agents/languages.default_extra_languages` | create path and web, through `default_extra` on each language of `GET /v1/agents/languages` |

ONE list per question: the two commercial tuples are the only declaration of what is sold;
`agents/languages.Language` is the one static copy (Pydantic needs it for the OpenAPI enum)
and `tests/product_languages_test.py` holds it equal to `built_language_tags()` and walks
every source file for a third copy.

## Fixed

| # | Where (0.7.4) | What was hardcoded | Wrong for | Now driven by |
| --- | --- | --- | --- | --- |
| 1 | `calevate_shared/languages.py:337-554` | All 23 language rows in code, endonyms in their own letters (Telugu letters in a `.py`) | the founder rule "Indian letters only in json"; one place to edit a language | `languages.json`, one entry per language; the module loads it |
| 2 | `calevate_shared/extraction.py:748` `_CODE_MIX` | Code-mix sentence for Telugu and Hindi only, in code | every other language's extraction prompt had no per-language entry to fill | `languages.json` `code_mix`, fallback "English" (`languages.code_mix`) |
| 3 | `apps/workers/call_language.py:46-55` `_SCRIPT_BLOCKS` | A second hand-typed script table: 8 scripts, no Gurmukhi, Odia spelt with the vendor code `od-IN` | a Punjabi call was read as the agent's language; an Odia call got a vendor tag on our own column | `languages.script_languages()` from the table's Unicode blocks |
| 4 | `apps/api/agents/turn_checks.py:393-400` `_SCRIPT_OF` | Third script table, letters written in code | a language added to the table was not checked until someone edited this | `built_languages()` scripts (`Script.char_class`) |
| 5 | `apps/api/agents/turn_checks.py:1018-1028` `_INDIC_BLOCKS` | Fourth script table in Indic letters; no Marathi key, so a Marathi reply with Telugu letters in it was never flagged | Marathi agents (staged) | `conversational_languages()` blocks, danda cut kept; a shared script (Hindi/Marathi) is skipped by its letters |
| 6 | `apps/api/agents/hosted_voices.py:100-111` `_LANGUAGE_NAMES` | Second names table, 10 languages; "Indian English" here, "English (India)" everywhere else | any voice accent outside the 10; the label drifted | the language table (`language_of_tag`), a region it does not declare named without one |
| 7 | `apps/api/crm/service.py:899`, `apps/workers/call_translation.py:322`, `apps/workers/pipeline.py:3339` | Last-resort call language `te-IN` | any account whose console starting language is not Telugu | `agents/languages.platform_default_language(tenant)` (after agent, then business profile) |
| 8 | `apps/api/ops/voice_comparison.py:84`, `voice_comparison_routes.py:124,372` | Voice comparison defaults to `te-IN` | an operator comparing for the language new agents start in | console `default_agent_language` (`voice_comparison.default_language`) |
| 9 | `apps/api/ops/voice_comparison.py:457` | Untitled round named "Telugu voices" whatever its language | every non-Telugu round | "<language> voices" from the table |
| 10 | `apps/api/ops/spoken_style_routes.py:275` + `apps/web/src/app/admin/ops/spoken-style/SpokenStyleScreen.tsx:41` | Ops > Spoken style opens on `te-IN` | an operator whose agents start in another language | the server lists the console's starting language first; the screen opens on the server's first |
| 11 | `apps/api/agents/live_apply.py:325` | Platform revision composed only the three offered languages | a staged language's sentence change never republished a test account's live agent | `built_language_tags()` |
| 12 | `apps/web/src/lib/agentState.ts:126` `defaultExtraLanguages` | A second rule for a new agent's extra languages; disagreed with the server (Hindi agent: web English only, server Telugu and English) and ignored the business profile | every business whose profile lists languages; every Hindi first agent | `default_extra` per language on `GET /v1/agents/languages` (the create path's own `default_extra_languages`) |
| 13 | `apps/web/src/lib/firstAgent.ts:296` `defaultLanguage` and `apps/web/src/lib/businessCapabilities.ts:116` `businessLanguage` | Two more web rules for a new agent's main language, each different from the create path | any account whose copy language and profile disagree | `new_agent_language` on `GET /v1/agents/languages`; `startLanguageOf` |
| 14 | `apps/api/agents/lifecycle.py:379` | Create default skipped the account's own agents: profile, then platform | a Hindi business with Hindi agents and no profile list got a Telugu agent | `agents/languages.new_agent_language`: profile, agents' main language, platform |
| 15 | `apps/web/.../agents/first/AgentTakingShape.tsx:103`, `QuestionsStep.tsx:146` | `lang="en-IN"` on the owner's text when no language is chosen | a Telugu or Hindi brief marked English to screen readers | no `lang` until a language is chosen |
| 16 | `apps/api/kb/service.py:1469-1470`, `apps/api/kb/pdf_render.py:199-200` | "Your agent reads Telugu and English text" | true of the font today, but written once for everyone and stale the moment a font is added | `pdf_render.FONT_SCRIPTS` x the account's languages (`kb/service.knowledge_languages`) |
| 17 | `calevate_shared/spoken_guard.py:135` `OWN_LETTER_LANGUAGES` | Per-language letter rule (`{"hi"}`) in code | the rule belongs beside the language's words | `spoken_style.json` `english_in_own_letters` (`spoken_style.english_in_own_letters`) |
| 18 | `apps/web/src/lib/api/businessProfile.ts:390-405` | Saving the profile's languages left the screens' language defaults stale for five minutes | an owner who changes languages then builds an agent | profile save invalidates `agentLanguageKeys` |

## Left as they are

| # | Where | What | Why it stays |
| --- | --- | --- | --- |
| L1 | `calevate_shared/languages.py` `OFFERED_LANGUAGE_IDS`, `STAGED_LANGUAGE_IDS` | The three sold, the four staged | The commercial list. Kept in code on purpose (reviewed with the sentences it needs); every other surface derives from it |
| L2 | `apps/api/agents/languages.py:110` `Language` | The seven built tags as a `Literal` | OpenAPI needs a static enum; held equal by `tests/product_languages_test.py` |
| L3 | `calevate_shared/config.py:747` `default_agent_language = "te-IN"` | Platform starting language | A console setting, which is where a platform-wide default belongs (BRD §1 Telugu-first) |
| L4 | `apps/api/agents/models.py:564` `server_default="te-IN"` | Column default | Fixed by its migration; backs only a bare INSERT; every app path names a language |
| L5 | `calevate_shared/engine.py:3181` `DEFAULT_PRIMARY_LANGUAGE` | `AgentConfig` default | Every app path passes the agent's own; the shared package cannot read the console |
| L6 | `calevate_shared/extraction.py:743` `DEFAULT_EXTRACTION_LANGUAGE` | Last resort of a bare shared call | Same reason; every app caller now passes the platform default |
| L7 | `apps/api/engine/thinnest.py:478` `_DOCUMENTED_LANGUAGES` | ThinnestAI's 37 console names | Vendor fact with its citation (create-agent.md:603-614, mirror 2026-10-08). STT/TTS selection (`engine_languages`) already reads the agent's own list (D-984) |
| L8 | `whatsapp/templates.py:53`, `forwarding/save_number.py:52`, `workers/whatsapp.py:827`, console `whatsapp_template_locale` | Template languages `te/hi/en`, `en` | Each is a Meta-approved (name, language) pair; a language is added with its approved body. External: Meta approval |
| L9 | `apps/api/agents/script_checks.py:131` `ANY_LANGUAGE` | `te/hi/en` per check | Describes which languages each detector has words for; widening is founder words in `call_words.json` |
| L10 | `apps/api/compliance/call_purpose.py:57,160-232`, `compliance/optout.py:289-307` | English and romanised-Hindi detector patterns in code | Compliance gate patterns (promotional-call and opt-out detection); native-script words are already in `call_words.json`. Moving them is a compliance change of its own against the detection tests, outside this area |
| L11 | `apps/web/src/lib/api/agentLanguages.ts:44` `WHILE_LOADING` | The three, shown while the server answers | A placeholder, never a default (`startLanguageOf` waits for the answer); ledgered in `tests/product_languages_test.py` |
| L12 | `apps/web/src/lib/languageNames.ts` | The web's one names table | Names any tag a screen holds, transcript and WhatsApp regional English included; `Record` over the generated union |
| L13 | Marketing pages: `solutions/page.tsx:127`, `(public)/telugu/page.tsx`, `marketing/home/hero.tsx:69,93`, `lib/marketing/compare.ts:100,191`, `lib/marketing/jobs.ts:65` | "Telugu, Hindi and English", "Telugu-first" | The founder's positioning and a true statement of today's offer. Needs the founder when a staged language is switched on (the console can do it without a deploy) |
| L14 | Dashboard reading language: `workers/call_language.py` (English turns, English and call-language summaries), every `toLocaleString("en-IN")` | Owner-facing text in English | Founder decisions 4-5 (10 Oct 2026): summary in English with a switch to the call's language, per-turn English. The web has no i18n catalogue and owner WhatsApp templates are approved in English only, so a per-business reading language would translate summaries under English labels: half a feature. Proposed as a D-row below |
| L15 | `apps/api/kb/pdf_render.py:123` | Knowledge font covers Telugu and Latin only | Hindi, Tamil, Kannada, Malayalam or Marathi knowledge is refused at publish. Needs Noto Sans fonts for those scripts vendored next to the Telugu one (a file download); `FONT_SCRIPTS` then names them and the refusal follows |
| L16 | `apps/web/src/app/c/[slug]/campaigns/ScenarioFlow.tsx:1596` | English as a scenario script's base | Founder decisions of 17, 23 and 24 Nov 2026 |
| L17 | `calevate_shared/spoken_style.py:755,921` | `SPOKEN_DATES_FALLBACK = "en-IN"`, English placed-call fallback | The safe fallback for a language with no entry, as this audit asks for |
| L18 | `apps/api/agents/specimen_scenarios.py:281`, `test_conversations.py:344` | `lines["en-IN"]` fallback | Same: safe fallback |
| L19 | `apps/api/copilot/prompt.py:505,546` | "(Telugu, Hindi, English or any other)" | Examples inside "reply in the language of their latest message" |
| L20 | `apps/api/agents/voices.py:236` | Cartesia note "Telugu is supported" | A vendor statement with its evidence note |
| L21 | `apps/api/engine/fake.py:451-467`, `apps/web/src/app/admin/ops/kit/sections/callFlow.tsx` | Fixed languages | The fake vendor's payload and the design kit's demo data |
| L22 | `apps/web/src/app/admin/ops/voice-comparison/VoiceComparisonScreen.tsx:186` | Opens on the first built language | An operator picker over every built language; the server defaults to the console's language when none is sent |
| L23 | 26 non-test `.py`/`.ts` files (comments, examples and per-language sentences such as `compliance/disclosure.py`) | Telugu letters in code | Outside this area, and `disclosure.py` holds the AI and recording sentences, which this lane does not touch. Listed for the lane or founder who moves them to json |

## D-row proposal

D-10xx (29 Nov 2026, languages and locale): one language table, in json. The 23 language rows
(endonyms, scripts and their Unicode blocks, Sarvam codes, code-mix) move to
`calevate_shared/languages.json`; every script table (`call_language`, `turn_checks` x2) and
names table (`hosted_voices`) derives from it, and the per-language letter rule moves to
`spoken_style.json`. A new agent's main language is one rule for the create path and every
screen: the business profile's first offered language, else the account's agents' main
language, else the console's `default_agent_language`; `GET /v1/agents/languages` carries it
(`new_agent_language`) and each language's default extras (`default_extra`), and the web's three
local rules are deleted. Fallbacks that said `te-IN` read the console's starting language.
Left for the founder: a per-business owner reading language (needs a web i18n catalogue and
Meta-approved owner templates per language), knowledge fonts for Devanagari, Tamil, Kannada and
Malayalam, and the marketing pages when a staged language is switched on.
