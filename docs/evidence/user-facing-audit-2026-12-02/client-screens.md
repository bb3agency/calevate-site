# Client screens: non-user-facing text (2 Dec 2026)

Lane `ux/screens`. Scope: `apps/web/src/app/c/**` and the shared pieces those screens render.
Method: grep of the route group for values rendered without a label table (`?? value`
fallbacks, `.replace(/_/g, " ")`, `{x.status}`/`{x.kind}` printed raw, `.id.slice`, `JSON.stringify`
in render), then a render test with server values this build has no words for
(`apps/web/tests/clientVisibleText.test.tsx`). Static copy is already guarded by
`internalReferencesGuard`, `plainLanguageGuard` and `formatterGuard`; this pass covers what
the server sends. Decision: D-1094.

## Fixed

### Server keys printed as they came (snake_case or lower-case keys) — 31 sites

The cause in every case was a copy table read as `lookup(TABLE, value) ?? value`, or a
hand-written `value.replace(/_/g, " ")`. One helper now does it: `lib/plainWords.ts`
(`plainWords(key)`, `wordsFor(table, key)`), and the seven separate humanisers
(`agentState.humanise`, `ui.tsx sentenceCase`, `OutcomeSplit.outcomeWords`,
`callColumns.sentimentWord`, `followUpCopy.humanise`, `jobs.humanName`,
`goalStage.defaultStageLabel`'s body) were removed or delegate to it.

| Screen | String | Why internal | Fix |
|---|---|---|---|
| Campaigns list | `promotional` / `service` (CSS `capitalize`) | `classification` key | `callKindWord` → "Promotional calls" / "Service calls" |
| Campaign settings | classification fallback | key | `callKindWord` (shared) |
| New campaign, template picker | `service — submitted` | classification + template status keys | `callKindWord` + `TEMPLATE_STATUS_WORDS` ("Being checked") |
| Campaign Calls tab | own outcome table; unknown → raw `call.status`; "Handed over"/"Not answered" disagreed with the call log | duplicate table, key fallback | `outcomeWords` + `endingLabel` (business outcome first, D-836) |
| Campaign test calls | unknown status raw | key | `wordsFor` |
| Campaign results | sentiment raw; tag `?? tag` | key | `sentimentWord`, `outcomeLabel` |
| Scenario flow | way out to a deleted step showed its stored id or "?" | step id | "A removed step" |
| Integrations delivery log | `delivered`/`retrying` (CSS `capitalize`); event fallback `lead.created` | status/event keys | existing `STATUS_WORDS`; event as words |
| Lead sources delivery log | `accepted`/`processing` raw | key | `OUTCOME_WORDS` |
| Lead sources | unknown source kind raw | key | `wordsFor` |
| Developers | key state, scope fallbacks | key | `plainWords`/`wordsFor` |
| Connected accounts, action account row | provider kind fallback | key | `wordsFor` |
| Action log (agent) | run source/status/provider/kind fallbacks | keys | `wordsFor` |
| Attention | unknown kind | key | `plainWords` |
| Call-backs | unknown status | key | `wordsFor` |
| Call log filter chip | `Only in_progress calls` | key | `wordsFor` |
| Follow-ups list/detail | status fallback; trigger kind fallback | key | `wordsFor` |
| Data rights | request kind/channel fallbacks | key | `wordsFor` |
| Auto-recharge | mandate status fallback | key | `wordsFor` |
| Account chooser | role fallback | key | `wordsFor` |
| Do-not-call list | source fallback | key | `plainWords` |
| Business verification | registration status fallback | key | `plainWords` |
| Agent roster/settings/voice/new agent, campaign agent pick | `te-IN` fallbacks via `LANGUAGE_NAMES ?? code` | language code | `languageLabel` (the one language helper) |
| Status badges (shared `ui.tsx`) | lower-case call state | key | `plainWords` |
| Lead detail captured value | an object detail printed as JSON | stored shape | "Visit date: 4 Dec · Visit time: 5 pm" |
| WhatsApp template choice | `t.name` with underscores | template key | `plainWords` |
| Lead details editor (campaign) | unknown field type option raw | key | `plainWords` |

### Ids shown — 2 sites

| Screen | String | Fix |
|---|---|---|
| Lead sources drawers (`rowName`) | `Website form · 9a3c1f2e` | "Website form · added 03 Nov, 11:30 am" (IST) |
| Leads bulk result | `Lead 0192f0aa` for a failed row not on the page | "A lead not on this page" |

### Internal labels — 3 sites

| Screen | String | Fix |
|---|---|---|
| Call page key moments, lead timeline, transcript tags | `Details · Suggested` | "Suggested" (model provenance, D-36 display) dropped; category "Details" → "Caller detail" |
| Lead details editor | "Column id", storage key in mono, error "An id must start with a letter, then letters, numbers or _." | Hidden path removed (its one caller already hid it); a name with no Latin letters gets a derived key; error now "Give every detail a name." |

## Left, with the reason

| Where | What | Why not here |
|---|---|---|
| `components/improvement/CallMistakes.tsx`, `lib/api/callMistakes.ts` (`script_proposed`, `no_job`, `with_team`) | state keys | lane `cq/call-page` |
| Pip replies | — | lane `ux/pip` |
| `components/arc/toast.tsx` `toast.code`, `ProblemNotice` detail | server problem codes and `detail` text | lane `ux/api-errors` |
| Screen facts lists (`{ key, label, value }` passed to Pip's page context, e.g. "Lead id", "Outcome tag") | ids and keys | not rendered; Pip's reading of the page |
| Lead sources "Details" disclosure | last 8 of the source id and key fingerprint | behind a tap for whoever wires the form (L3-13); support quotes it |
| Settings → models, agent model line | model tier names | the client chooses a model (`offerable_models()`); a deliberate product surface |
| Messaging consent unknown status in mono | quoted on purpose so an owner can report it | fail-visible by design |
| Developer screen HTTP status codes | `404` etc. | the developer screen is for developers |

## Guard

`apps/web/tests/clientVisibleText.test.tsx` renders the call log, the attention queue and the
campaign list with server values this build has no words for (an unknown call status, mood,
attention kind, campaign status) and fails on a uuid, a snake_case token, a provider name
(D-679) or an internal word (`payload`, `webhook`, `schema`, `null`, `undefined`, `NaN`) in the
visible text. It also drives every shared label helper with an unseen key.

Not done: a browser pass against seeded data. The dev server needs a running API and a seeded
account; the render tests use the same components with the same fixtures shape.
