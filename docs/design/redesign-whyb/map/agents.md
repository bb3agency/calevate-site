# Map: lane `agents` (client agents, knowledge, AI help, Pip)

Read from source on branch `ui/colour` at e9419a8b7. The "before" folder held only admin photos and `home.png` when this
was written, and `before.json` was empty: the only photo used is `scratchpad/ui/agent.png`. Everything below is from code.

Paths: `AG/` = `apps/web/src/app/c/[slug]/agents/`, `AG/id/` = `AG/[agentId]/`, `KN/` = `apps/web/src/app/c/[slug]/knowledge/`,
`CMP/` = `apps/web/src/app/c/[slug]/campaigns/`, `C/` = `apps/web/src/components/`.

## 0. Read first: things that decide every screen here

1. **There is no script editor and no test panel at `agents/[id]/script` and `/test`.** Both are redirects
   (`AG/id/script/page.tsx` to `?section=overview`, resolved to the "What it says" tab; `AG/id/test/page.tsx` to
   `?section=training`, resolved to "What it knows"), through `AG/id/tabRedirect.ts`, keeping every other query value. Nothing to
   restyle on either address; both must keep redirecting. The components in those folders are drawn elsewhere (table in section 1).
2. **Dialogs, drawers and Pip's side panel are portalled to `document.body`** (`C/console/drawer.tsx`, `C/modalDialog.tsx`,
   `C/copilot/CopilotDock.tsx:343`, `C/arc/toast.tsx`, `C/authn/stepUpPrompt.tsx`). A `data-look` wrapper around a page does NOT
   reach them. Put `data-look` on `<html>` (set by the client shell from the route, before paint and on client navigation) or
   carry it onto each portal. On `<html>` a campaign route has no attribute, so dialogs and Pip there stay old. Recommended.
3. **The page title is drawn by the top bar, not the page** (`ClientTopHeader.tsx:81`, `<h1>` from `lib/clientPageTitle.ts`), and
   several screens deliberately have no h1. The new look wants it on the page. One decision for the shell: on a `data-look`
   route the bar stops drawing the title and `PageHeader` draws it as the h1 (phone too). Until then two titles would show.
4. **Agent colour does not exist in data.** `AgentOut` has no colour and no `created_at`. Decision: one helper in the shared kit,
   `agentColour(id, roster)`: hash of the id into 8 colours, then the next free colour among the roster read in id order
   (ids are uuid v7, so id order is creation order). No new read: the sidebar already reads `useAgents`
   (`ClientSidebar.tsx:131`), same query. A deleted agent is drawn grey.
5. **The mock's avatar colours fail AA for a white letter**: #1FAE63 2.88:1, #E2702C 3.19:1 (#6B46D6 6.05 passes). The initial is
   decoration beside the name (`aria-hidden`), but `contrast.test.ts` forbids white on `--brand`, and it reads poorly. Use
   darker fills (about 4.5:1) or a dark letter on a light tint. Menu group text #7B8B83 is 3.58:1 on white: darken it. The result chips all pass.
6. `StatusPill` (`C/console/statusPill.tsx`) is today a dot and a word, no fill. The filled chip must come from `data-look`, not from a
   change to the component: campaigns draw it through `CampaignStatusPill`, and the agent page draws campaigns' own pill too.

## 1. Shared pieces: who else uses them

**CAMPAIGNS and INBOUND (must not change for campaigns; look only through tokens or `data-look`)**

| Piece | Campaigns | Inbound line | Elsewhere |
|---|---|---|---|
| `AG/id/script/ScriptPartsEditor.tsx` (the script editor) | `CampaignWorkspace` | `InboundLineScreen` | not on the agent page |
| `AG/id/script/ProposalReview.tsx` + `ProposalEditors.tsx` (Pip's changes, tick and edit) | `CampaignWorkspace` | `InboundLineScreen` | - |
| `AG/id/script/RehearseDock.tsx` + `C/rehearse/*` (Rehearse, What it is told) | `CampaignWorkspace` | `InboundLineScreen` | - |
| `AG/id/script/StepExamplesEditor.tsx`, `GeneratePart.tsx` | `ScenarioFlow` (and inside the two above) | inside the two above | - |
| `AG/id/script/PipProposal.tsx` (`LeftOutNotice`) | `CampaignWorkspace` | `InboundLineScreen` | `C/scriptDraft/ScriptDraftView` |
| `AG/id/script/{scriptModel,stepExamples,scriptDiff,useMedia}.ts` | yes | scriptDiff | logic only |
| `C/scriptDraft/*` (Pip writing live, Keep, Discard) | `CampaignWorkspace` | `InboundLineScreen` | Pip's panel (`PanelDrafts`), admin kit page |
| `C/scriptChecks/*` (script needs fixing, changed elsewhere) | Workspace, Flow, LaunchGate | `InboundLineScreen` | - |
| `AG/panels/extractionRow.tsx`, `extractionDraft.ts` | `CampaignNotes` | through `CampaignNotes` | marketing mock-up reads the draft file. **Not used on the agent page** |
| `AG/panels/teamAlerts.tsx` (`Tick`, `Group`, `WhoHears`, anchors) | `JobAlerts`, `CampaignNotes` | through `JobAlerts` | agent Settings tab (`TeamAlertsPanel`) |
| `AG/panels/openingLineFix.tsx` (`RoomCounter`, `roomLabel`, `spokenLength`) | `BriefFields`, `PipScriptAsk` | through those | first agent; `IntroducedOpeningFix` only on Settings, Call notices |
| `AG/first/FirstWordsPlayer.tsx` (Hear its first words) | `CampaignBoosters` | through `TestCallForm` | first agent |
| `TestCallStatus.tsx`, `TestCallTranscript.tsx`, `C/ownNumberTick.tsx` | `CampaignBoosters` | through it | agent Try it, first agent, dashboard trial panel |
| `C/copilot/AskAssistant.tsx` | `CampaignScreen`, `LaunchGate` | - | agents list, knowledge, calls, leads, follow-ups, settings, admin |
| `CampaignStatusPill`, `LineStatusPill` (theirs, read by us) | own | own | agent page "Its jobs" |
| `CMP/FoldSection.tsx`, `CMP/PipScriptStatus.tsx` (**theirs, read by us**) | own | yes | Knowledge, Company training (`KN/HowTheySpeak.tsx:48-49`) |

Inbound is built from campaign parts (`FoldSection`, `SourcePicker`, `ScriptVersions`, `PipGenerateBand`, `TestCallForm`), so it cannot
take a look that needs those files edited. Safe order: convert the script editor family with Inbound, by `data-look` only.

**Shared, but not with campaigns**: `AG/first/shell.tsx` (`StepScreen`, `StepRail`, `ChipChoice`, `TickRow`): new agent, Go live,
`C/paperwork/PaperworkDialog`. `AG/AgentLifecycle.tsx`: Go live, dashboard trial panel. `C/engineCatalogueList.tsx` (voice list): voice
tab, new agent, first agent, admin. `C/callHandlingRows|VoiceRows`: Settings call handling, admin. `C/modelTierSetting`: Settings models.
`C/improvement/QuestionsToAnswer`: Knowledge. `C/console/settingsLayout`: Business profile, admin. `C/copilot/workspace/*`: admin assistant.

**Only on the agent page (free to change)**: `AG/id/sections/*`, `AG/id/tour/*`, `AG/id/test/*`, `AG/id/script/{PutLive,PromoWarning,ImprovementReview}.tsx`,
`AG/actions/*` (except `params.ts`, which Integrations reads), `AG/panels/{callHandling,callerContinuity,callerScreen,delivery,handover,handoverRow,openingNotices,publishing,voiceNotes,voiceTuning}`,
`C/improvement/{TryChat,SavedTests,CallMistakes,TryPart}`. So **the agent's "Test your agent" panel is not the test panel of
campaigns and inbound lines** (that one is `CampaignBoosters.TestCallForm` + `TestCallList`).

---

## 2. Agents list: `/c/[slug]/agents`

**Files** `AG/page.tsx`, `Roster.tsx`, `AgentBadge.tsx`, `LaneGuide.tsx`, `AgentReadiness.tsx` (score chip), `loading.tsx`, `openSettings.ts`.
**Who** every role; making and deleting need `org:manage` (refusal in words). Trial sidebar calls it "Your agent", and while the first
run is due the sidebar sends there to `agents/first`. View-as sees it, writes are parked or refused. From: sidebar, dashboard agents list.

**Keep list**
- State chip "N of M live", warn at 0, only with agents (`page.tsx:104`). Ask Pip button "Let Pip do this" with prompt "Look over my agents and tell me what to improve first." New agent (filled).
- Trial notice `TrialLockNotice lock="agents"` (title, body, ⓘ, "Add credit to go live" link): only when `trial.test_calls_only`.
- Loading: 4 skeleton rows; error: `ProblemNotice` + Try again; both may show over old data.
- Empty: picture, "No agents yet.", "Meet your agent" to `/agents/first` (`Roster.tsx:126`).
- From 6 agents (`FIND_FROM = 5`): search "Find an agent", chips All / Working n / Off n / Not live yet n; no match: "No agent matches." + Clear.
- Order: working first. Row: whole row opens the agent; name (title tooltip); direction, language, number count (not for outbound-only), "AI model: X" only when its own; "Today: N calls · N interested · last 5 min ago", or, if today's read has not come, lifetime "N calls · last <date>".
- Row chips: readiness (score, "out of 100", band word; from `useAccountReadiness`), voice quality "Clear/Studio voice", live state: Deleted / Being set up / On for test calls / Ready, not taking calls / Live / unknown word.
- Row: Try it (opens What it knows) and ⋯ Open, Open its settings, Delete….
- Delete dialog: working agent gets "X is taking calls", "Switch it off", "Keep it" instead; otherwise "Delete X?" with 4 consequence lines, refusal, error. Toasts "X deleted", "X switched off".
- "Deleted (n)" fold: "No calls. Open one to bring it back."; same rows plus "Deleted <date>", no menu, no Try it; its own error.
- "When changes reach callers" fold (only with agents): scripts line, agent settings line, server's precedence rule, lists "Waits to be applied", "Applies straight away", "Ask us", call limit sentence; loading and error.
- Deep link: `OPEN_SETTINGS` query with exactly one agent goes straight to its Settings. Row entrance animation. Pip facts (counts, directions).

**Wrong today**: no colour or mark tells agents apart; three grey lines per agent carry equal weight; the state chip floats alone with no sentence; three chips side by side (readiness, voice, live) compete; the page stops at 56rem on a wide screen.

**What changes**
- Title "Agents" + "**3 of 4 agents** are taking calls. **38 calls** today, **9 interested**." From the roster and `useAgentsToday` (already read in `Roster`; lift it to the page). On a test-calls trial: "Asha is on for test calls." Do not say "booked": the read has calls, answered, interested only. While today's read is missing, only the first sentence.
- Right: Ask Pip (bordered), New agent (green).
- One white panel "Your agents", one row per agent on hairlines: 36px colour mark; name + state chip; facts line; today's line with the interested count in blue; readiness and voice quality as quiet text at right; Try it (small bordered); ⋯.
- Search and chips in the panel's head. Deleted and "When changes reach callers" as two folded panels below.
- Colours: Live green, On for test calls green, Ready/not taking calls amber, Being set up and Deleted grey, readiness band green/amber/red text.

**Shared** StatusPill, PageHeader, EmptyState, ConfirmDialog, Disclosure, RowMenu, SearchField, ChipGroup, AskAssistant: all also in campaigns.
**Tests** `agents`, `a11y`, `agentsColourCoding`, `agentLiveState`, `analyticsWaveB`, `callHandlingRedirect`, `agentScreensShortCopy`, `agentScreensPhone`, `adminTenantDetail`.
**Risk low. Size S.** One list, text pins only.

---

## 3. One agent: `/c/[slug]/agents/[agentId]`

**Files** `AG/id/AgentWorkspace.tsx`, `sections/agentHeader.tsx`, `agentSections.tsx`, and one file per tab (each lazy, prefetched when idle). **Who** every role; writes need `org:manage`
(`agents:write` to try it, `kb:write` to teach, `billing:read` for spend). From: list, sidebar agent links, dashboard, campaign and line pages.

**Keep list: frame**
- Back link "All agents". Name, live badge, one line: live detail (or with "Status: …" when the two disagree), voice quality and ₹/min (`voiceTierLine`), "₹X this month" / "Nothing spent this month" (only with `billing:read`).
- "Taking calls" switch with ⓘ (what the next press does); busy words; disabled states. On a trial the switch gets it ready rather than live. Get it ready (status `prepare` allowed), Try it (`data-tour="try-it"`, goes to What it knows).
- "Put it live" only when an admin-staged script waits (`out.has_pending`), dialog "Put the waiting changes live?" with from-next-call line, voice line, offer warning (`PromoWarning`: lines, "and N more", "Not checked in…", Ask Pip to rewrite, Why?), then the status "Live from the next call" / "Saved; callers hear it once it is on".
- ⋯ Undo waiting changes (staged only; confirm dialog, refusal as hint), Delete… (goes to Settings).
- "Calls (N)" to the filtered log ("Calls" while unread). "Show me around" (tour; also `?tour=1`; green until seen, per person). "Make a test call" (trial, ready agent).
- Refusal note, `LifecycleError` (missing profile items, Read and accept, fix link), undo error.
- Deleted agent: "Read-only while deleted. It comes back switched off.", "Bring it back", and a body with What it is + Model read-only.
- Loading skeleton, error with the back link, error over old data.
- Six tabs `?section=` script, knowledge (count badge = open questions), actions, notes, voice, settings; old names overview, calls, training, test, captured, model, advanced still resolve (`LEGACY_SECTIONS`). Unsaved guard on tab change: "Leave without saving?". Tabs scroll on a phone; keyboard arrows, manual activation.
- Tour of 5 steps (ring + card, sheet under 640px, Back/Next/Done, Escape). It finds tabs by role and the label "About this agent", Pip by the exact button name "Ask Pip", and `data-tour`: do not rename.

**Keep list: What it says** (`sections/whatItSays.tsx`)
- "Changes waiting to go live": each headline, why, "Waiting since", "Callers hear the old version until then.", "Review and put live" button. Pending read error.
- "What it says at the start of every call": the truthful-answer sentence; "Says it is an AI: on/off. Says the call is recorded: on/off. Set once for all your calls."; Change for all calls.
- "Its jobs": each line or campaign: icon, name, Answers calls / Calls people, status pill, "First thing it says: “…”" / "No first words written yet." / "Couldn't read its first words.", "Change what it says" to the job's script. None: "No job yet. It says nothing until it has one." Then "Give it a job" / "another job": Call people (not inbound-only), Answer calls (makes a line and opens it; not outbound-only).
- Checklist "Before its first call" / "Still to set up" / "Ready for calls" (folds when done; done rows fold on a phone; first open row marked "Do this next"): give it a job (Inbound, Campaigns), choose a voice, phone number (not outbound; trial wording), calling credit (free until / ₹ left / stopped, Top up), accept agreements (Review), switch it on (Get it ready on trial; reason when agreements are open). Each has "Couldn't check this." + Try again.
- "How ready it is": gauge, "Fix these to raise it" with +points links, "Nothing to fix. Ready for callers.", "Also worth doing" links with Why, fold "How the score is made" (each part, points, meter).
- Suggestion "Do X's callers follow along on their phone? / need time…?": reason, ⓘ, Turn both on / Guide them on screen / Give them time, Not now. Only to owners, only when suggested.

**Keep list: What it knows** (`training.tsx`, `tryIt.tsx`, `tryOn.tsx`, `AG/id/test/*`, `C/improvement/*`)
- Questions to answer: count chip; each question, why line, Latest call link, Review answer / Answer; form with drafted source note, voice typing, Keep this answer / Save answer, Cancel, "Not something we answer" + reason; "All answered."; `?question=` focus and "That question is already answered."; refusal.
- Mistakes on real calls: each mistake, calls line, state pill, Review it (the fix's line or campaign), Undo, Hear the last one, "What it should do", Show all N / Show fewer; speech-mistake lines; "No mistakes found…".
- Try it: "Try it on" choice: Just the business / each line / each campaign; a job shows its own link (Open its test call / Open the campaign). Chat: transcript, "Found it in what you taught", "The agent is answering…", Start over, cost note. Call: your number, own-number tick, Ring my phone, "N of M test calls used today", blocked reason, live follow, transcript, which number it rings from, Get a number, and the four "no call yet" lines.
- Facts and answers fold: total in the title, first 5 facts (pin mark), "and N more facts", Open What your agents know, and the whole Teach your agents box (section 6).
- Test your agent fold (opens itself while running or with fixes waiting; subtitle last run + own tests; anchor `PRACTICE_CALLERS_ANCHOR`): first run (prices missing notice, Run the tests), How this works popover (rules, cost note, last run, history), running (round n of m), stopped (Try again), verdict (headline, score bar, detail), next step (See the fixes / Fix N with Pip / setting link / Test again), Add new tests, Add practice callers, "Script fixes go to" picker, unchanged notice, Pip stop note, Pip fixing progress; results list with per-test chip, Fix it, Add answer, setting button, See the chat (tries, bubbles, language, actions), Why? details, Open the script, Not a problem; folds OK and Not a problem; "ours to fix" line; suggested-fixes review with fact ticks; Your own tests (list, delete, Write a test, Save a test from a call; max 20).

**Keep list: Actions** (`AG/actions/*`)
- Line "Things it can do on calls. Changes apply at once."; refusals; master switch "Use actions on calls".
- "On this agent": rows with logo, title, problem chip (Not connected, Not finished, Needs a template…), one-line summary, switch, Manage. Empty state. "Add an action": know the caller, bookings (business's own words), WhatsApp, payment link, CRM, own API; unavailable words; sheets is no longer offered but existing ones stay. "After the call": two links.
- Inside one: ← All actions; title, logo, line. Booking: switch, Calendar, Length, Hours, Days with Change; half set up; Try it (time check with answers); "The two steps behind it" (each Manage: Change, Test it, Recent runs, Remove). Booking form: account, length, hours (or per-day hours), days, Advanced calendar, blocked reason.
- Other action: switch, Set up, Account, What your agent is told, problem, Try it (real run, phone, values, JSON result), Recent runs, Advanced name, Add another like this, Remove (dialog); "This runs after each call" move notice. Form: provider, per-kind fields, account row (connect, pick, none), Advanced (what it is told, values it sends, what it says while working, name).

**Keep list: What it notes**: per job: name, Open line/campaign, the list of details; "No job yet…"; Change in Lead details; "How its calls can end": label, meaning, where the lead moves; "Only the outcomes every business shares."
**Keep list: Voice**: Voice callers hear (ⓘ, unnamed note), quality and rate (Add credit), New voice waiting; the voice list (platform note, filters language / man or woman / tone, Platform default, Clear and Studio groups with prices and model surcharge, language groups, In use, reasons, preview, Studio "Your opening", Show every voice, Use this voice bar); How it sounds (speed, loudness and emotion for Studio, Reset, Hear it, samples left, Save); Background sound; How it should sound (notes, Teach, retire, limit); Languages with Change (to Settings `#what-it-is`).
**Keep list: Settings**: How it handles calls (longest call with editor, most one call can cost, give callers time, pause, hang up, wait for hello and how long, quiet caller, filler lines and wait, ask again: each with source, ⓘ, editor, "Just this agent / All my agents"); Transfer to a person (switch, people with order, note, available, add, Save the list, on duty now, recent handovers, how it works, platform-cannot state); Remembering callers (paused and re-accept, confirm statement, privacy line, charge line); Caller follows along on a screen; Alerts (`#team-alerts`: who hears, during the call, links to each job); Model; What it is (`#what-it-is`: name, direction, purpose, main language, other languages, language-changed offer); Leads and calling hours link; Delete (or "It is taking calls. Switch it off first.").

**Wrong today**
1. The header is four rows (name, wrapped dot-joined line, buttons, two green links) before the tabs.
2. Six to eight full-width blocks per tab on one ground with only headings between: nothing is visibly a unit, and lines run 1120px wide.
3. The agent has no identity; "Asha" is smaller than the bar's "Agents".
4. The first block is often the warning list of waiting changes, and its button does nothing (bug 1).
5. On What it knows, questions, mistakes, trying, facts and tests have equal weight although only the first two ask for something.

**What changes**
```
[mark] Asha  (Live)                                        (switch) Taking calls (i) [Try it] [Put it live] ...
Answers and makes calls. 214 calls so far, Rs 430 this month, Studio voice at Rs 6.00 a minute.   Calls (214) . Show me around
[What it says][What it knows 12][Actions][What it notes][Voice][Settings]
```
- Summary sentence from what the header already reads (live detail, `useAgentStats`, `useSpend`, pending voice tier). "Today" would need the existing `useAgentsToday` added here: an existing endpoint already polled by the list, no API work.
- Main action: Put it live (green) when something waits; otherwise Try it is the green one. Never two filled.
- What it says: waiting changes full width (amber line). Left panels: Start of every call, Its jobs. Right 372px: Before its first call, How ready it is; the suggestion under them. DOM order stays notices, jobs, checklist, readiness (pinned by `agentDetail.test.tsx:1110`).
- What it knows: left Questions to answer, Mistakes, Try it (chat and call as two halves); right Facts and answers, Test your agent as panels that keep their folds. When a test is open it takes the full width.
- Actions: master switch in the panel head; left "On this agent", right "Add an action" + "After the call". One action opens as one panel with the back link.
- What it notes: one panel per job, outcomes as chips beside their meaning. Voice: left the voice list; right voice now and rate, How it sounds, background, notes, languages. Settings: one panel per section in today's order; Delete last, red text, plain panel.
- Phone: everything stacks in today's order.
- Colours: mark = agent; Live green, waiting amber, not connected / mistakes back red, questions blue, test verdict green/amber/red; every chip keeps its word.

**Shared**: see section 1. Campaigns also use PageHeader, Section, SettingRow, SaveBar, NoticeBox, Checklist, StatusPill.
**Tests** `agentDetail` (big, order and wording), `agentScreensShortCopy`, `agentScreensPhone`, `agentScreensAudit`, `agentTour` (pins `text-brand-strong` on its trigger), `agentTestSection`, `improvementReview`, `voiceNow`, `clientVoiceTuning`, `voiceNotes`, `callHandling`, `voiceChoiceIsTheClients`, `teamAlerts`, `unsavedGuard`, `actionJobs`, `agentActionsAccess`, `agentActionsConfirm`, `agentRouteLoading`, `businessCapabilities`, `plainLanguageGuard`, `tryItRingsFrom`, `paperworkResolver`, `agentLifecycleError`, `callMistakes`, `teachQuestions`, `teachLoop`, `routeBundleSplit` (the tabs must stay lazy), `deepAuditD1`, `credits`, `topup`, `a11y`.
**Risk high. Size L.** Largest surface in the console, many wording pins, live switches. Do it as frame + What it says, then one tab per change; the look scope can cover the whole route from the first one.

---

## 4. `/agents/[id]/script` and `/test`
Redirects only (section 0.1). Keep both and every carried query value. The script editor family is drawn at
`/c/[slug]/inbound/[lineId]` and `/c/[slug]/campaigns/[id]?tab=script`.
**What the editor must keep when Inbound is converted**: part rows with first line and "N to check", GeneratePart (Write it in + language, Ask Pip to change it), per-part Save/Cancel, "Save or cancel this part first.", step fields, examples per language with counts and limits, warnings with Why?; proposal review ticks, kinds tally, now/suggested marks, Why?, Review/Update/Cancel/Reset, "Add N of M to my draft", Discard, over-the-limit and fix-first alerts; Rehearse and What it is told drawers; draft timeline with Stop, Keep, Discard.
Colour here means added/removed (green/red) and stays.
**Tests** `scriptPartsEditor`, `proposalReview`, `stepExamples`, `scriptModel`, `scriptChecks`, `rehearse`, `pipLive`, `pipLiveReducedMotion`, `scriptDraftKeepRefused`, `auditLaneB`, `auditY1`, `scenario*`, `campaignTabs`, `campaignFlowSave`. **Risk high** (campaigns), **size S** if done only by tokens.

---

## 5. Making an agent

### 5a. Meet your agent: `/agents/first`
**Files** `AG/first/*`. **Who** owners (`org:manage`); others get a refusal note. Trial first run; also the empty list's button. View-as: view only wording.
**Keep list**
- Title "Meet your agent", 3-step rail (done steps go back; phone shows "Step n of 3 · name"), "Skip for now", "Your agent so far" card (mark, name, language, Draft / Ready to try, four pieces with done ticks: voice with preview and Change, first work with its opening, what it knows with files and "N more in Knowledge"; a fold on a phone) and the "n of 4 ready" meter. Spoken "X is done.". Loading and each read's error.
- Brief: "Speaks first in" picker, text (count, written-from-details note), Say it (pieces left, not-kept line, failures), Add a file (which files?, drag and drop, reading/failed/Try another/Remove, limit), Examples, What it does first (cards with flow, suggested line), Continue with the reason it waits, "Talk it through with Pip instead" or why Pip is off, unsaved guard.
- Questions: reading screen, failed + Try again, none needed, one at a time (dots, choices that move on by themselves, text, address, services and prices, hours with summary), Skip this question, Skip the rest, Skip the questions, disclosure, Back.
- Agent: name, first language tiles, also speaks chips, switch line; after it is made the full voice list.
- Work: choices, suggested, writing, ready-made notice, failed, written.
- Hear it: honest lines, first words, Hear its first words (parts, no call no minutes), number, trial minutes, agreements ticks with each document, pledge with text, own-number tick, Call me now with the reason it waits, no-test-line and limit states, needs-a-voice line; call stage (preparing, dialling, ringing, talking with clock, ended, missed, limit, error) and their buttons (See what it caught, Call me again, Use another number, Add credit, Choose a Clear voice, Change what it says, Type to it instead, Try again).
- Result: summary or "Reading your call…", captured details, recording, conversation fold, change links, Call me again, Make it yours; missed version. Team: agent card, trial chips, Go live card (4 steps, in review / needs you), lead form link, Show me around, Go to my dashboard. Pip version of the whole flow. "Your first agent was deleted."
**Wrong today**: two h1 on the page; the agent card and the step compete (both white, same weight); the mark is always the same colour, so it does not become "this agent"; the rail, title and Skip take a row above a second title.
**What changes**: keep the two columns. Left one panel per step, title at page size, one line under it, green main button bottom right as now; right panel "Your agent so far" with the agent's own colour from the moment it exists. The rail is green for done, deep green for now. No dark panels. No summary sentence with numbers: the step's hint is the sentence.
**Tests** `firstAgent` (large), `auditW7FirstAgent`, `waitUntilReadyClient`, `trialTestCalls`, `simpleCopy`, `agentRouteLoading`, `paperworkResolver`, `clientSidebarGroups`, `dashboard`, `a11y`, `openingLineRoom`. **Risk medium** (every new owner's first screen, live call states), **size M**. `StepScreen` and `StepRail` also move Go live; `FirstWordsPlayer` is in campaigns.

### 5b. New agent: `/agents/new`
**Keep list**: 2-step rail Name, Voice; "Your new agent": name (checked on submit), language, the honest-answer list with "How this works", Create agent, "created off" line, "More choices"; voice list, Continue or Skip; finished: "X is set up", voice chosen or not, New Inbound line, New campaign, Try it on your business, Go to the agent, Choose a voice. More choices flow (full screen, × or Back): what it does, name and language, longest call fold, review rows, Build this agent; "X is created" panel. Loading, refusal, read error with Try again. Pip can fill the fields.
**Wrong today**: nothing on the page is a panel; the final screen's two equal actions are followed by three loose green links.
**What changes**: title "New agent" + "Name it, pick a voice, then give it a job."; one 640px panel per step; the finish shows the agent's colour mark and two choice panels (answer calls, call people), links as one row. 
**Shared** `SetupStep`, `NewAgentRail` (= first's `StepRail`), `StepFlow`, voice list. **Tests** `agentCreate`, `agentStarter`, `goLive`, `copilot*`, `shellNavigation`, `a11y`. **Risk low. Size S.**

---

## 6. What your agents know: `/c/[slug]/knowledge`

**Files** `KN/*`, `C/improvement/QuestionsToAnswer`. **Who** every role; adding needs `kb:write` (staff only if the owner allows it), profile and training need `org:manage`. Not in the short trial sidebar.
**Keep list**
- Description, refusal note, notes read error.
- Teach your agents box (open at the top, also inside the agent page): five ways. Type or say it (voice, example chips, "Teach this" opens Pip, sorting state, review list with keep / Edit / Pin, Save N facts, Discard, saved tick and note); What you offer (name, price when the business quotes prices, note, reason it waits); Question and answer; Photo or file (what you can send ⓘ, size limit, upload percent, PDF line, "Let Pip read a photo or file"); Website link (ⓘ). "No approval needed" line. All ways stay mounted, so typed text is kept.
- Tabs: What they know; Questions to answer · N (`?tab=questions`, `?question=`); Company training (`?tab=training` or `speak`).
- What they know: "N things your agents know", "N not working", "N waiting", jump links (business details, pinned, facts, files, pages, notes), search with "Nothing matches…", groups each with count and ⓘ: Pinned facts (add form, edit, Unpin, Remove, move up/down, agents that do not have them yet with links), About your business (link), Services, Questions (edit, remove), Facts and answers (state: Reaching your agents / Waiting for review / In use), Files and Links (row: kind, size, page changed, state, meaning, learned count, show what it learned / read, call instructions, progress steps, Read it and confirm, ⋯ Read it / Open / Remove, reader drawer with pages, Rename, Replace file, Read it again, Remove), Notes (rename, Preview, Remove, put back), Scripts (Inbound, Campaigns links). First-use empty state with "Answer the first questions". Every loading and error state.
- Company training: lead line, refusal; About the business (text, limit, Edit/Save/Cancel, show more); Training (version, Pip's state, why rewritten, edits kept, disclosure, what is missing, newer knowledge fold, failed + retry/dismiss, refused, Edit, Rewrite now); Collapse all / Expand all and the remembered fold.
- Staff switch "Let staff add to what your agents know" at the foot.
**Wrong today**: the teach box fills the first screen, so what is known starts below it; the count is a bare line under the tabs; up to nine groups in one narrow column; Company training uses campaigns' coloured folds, so this page has two visual languages.
**What changes**
- Title "What your agents know" + "They know **214 things**. **3 questions** need an answer, **2 files** are waiting." From `knowledgeTally`, `useTeachQuestions`, `uploadState`: all read by the page today (lift the tally out of the tab). Main action: "Teach your agents" moves to the box; with open questions it is "Answer 3 questions".
- 2 columns from 1024px: left the tabs and groups as panels (files as a row list with the kind icon); right 372px, sticky: the Teach box, always open, then the staff switch. Phone: Teach box first, as today.
- Company training: draw the two sections as normal panels that still fold, with Collapse all / Expand all, on our own panel; **do not edit `FoldSection`**.
- Colours: in use green, waiting amber, not working red, reading blue, questions blue.
**Shared** `AddArea` with the agent page; `PipAskRefused`/`PipFailed` with campaigns and inbound; `SearchField`, `Tabs`, `FileDrop`.
**Tests** `knowledgeWhatAgentsKnow`, `knowledgeUploads`, `knowledgeReader`, `knowledgeNotes`, `knowledgeProfile`, `knowledgeReach`, `knowledgeApproval`, `knowledgeClaims`, `knowledgeLink`, `howTheySpeak`, `teachLoop`, `teachQuestions`, `agentsColourCoding`, `auditW2`, `auditY6`, `auditLaneB`, `businessCapabilities`, `businessCopy`, `formValidation`, `plainCopyKnowledgeLeadsIntegrations`, `agentScreensPhone`, `a11y`. **Risk medium** (typed text must survive a column move; folds pinned), **size M**.

---

## 7. AI help: `/c/[slug]/ai-assist`
**Files** `ai-assist/*`. **Who** owners (`billing:read`); others see one refusal line. Not in the short trial sidebar.
**Keep list**: month; notice for paused (ⓘ), finished, or ceiling reached (AI help is off, calls carry on, See what more AI help costs with the charge dialog, or why more cannot be bought; "Added" line); AI help used (ⓘ), amount used of allowance, amount left, about N more uses / none left, meter or "No AI help is included"; Preparing your files and facts (+ jobs); Extra added; How it is billed rows (included, extra, used, of which preparing, left); "Calls, campaigns and leads are never affected."; overdrawn lines with Why?; loading, error, refusal. Pip facts.
**Wrong today**: the same figures appear three times (headline, two tiles, list) with no panel separating them; no sentence says the answer.
**What changes**: title "AI help" + "**₹42.10 used of ₹100** in December. About 310 more uses." Left panel: used, meter, left; right panel: How it is billed (all rows). The two tiles become the second line of the left panel. Action top right only at the ceiling: See what more AI help costs. Colours: meter green, amber near the end, red over. 
**Tests** `aiQuota`, `simpleCopyLegal`, `a11y`. **Risk low** (money words stay as they are), **size S**.

## 8. Pip: `/c/[slug]/assistant`
**Files** `assistant/AssistantScreen.tsx`, `C/copilot/workspace/*` (Activity, Switch and the frame are also the admin's). **Who** every role; view-as: "not available" with the reason.
**Keep list**: description; live strip for a running or finished task; tiles Waiting for you, Running now, Routines on (open their tab); tabs Conversation, Approvals (n), Tasks, Routines, Activity, Settings (`?tab=`); conversation stays mounted.
- Approvals: row with summary, asked time, background-task note; opened: title, what changes, now, after, cost, can it be undone, decide by, refusal; Approve, Decline; a plan shows the plan card; result sentence; empty state.
- Tasks: Plans, then tasks with goal, time, status, progress, result, Review approvals, Stop. Routines: promise line, New routine, rows with schedule, next run / off, switch, ⋯ Run now, Edit, History, Delete; editor (examples, name, what to do, days, time, review), history table, empty state. Activity: status, time, background task, sentence, refusal, Undo, Show older, "N new entries". Settings: on since, Turn Pip off (dialog) or owner only, turned off on, consent.
**Wrong today**: three borderless tiles above tabs that repeat them; the conversation is a bordered box inside an unboxed page; nothing says what needs the owner first.
**What changes**: title "Pip" + "**2 changes** wait for you. 1 task is running, 3 routines are on." (the same three reads). Left: tabs and their panel. Right: "Waiting for you" (first approvals with Open, from the approvals read), Running now, Routines on as a short list; each still opens its tab. Main action: Review approvals when any wait, else New routine on that tab only. Colours: waiting amber, working blue, finished green, stopped red, undone grey.
**Tests** `copilotWorkspace`, `pipConsent`, `noticeStyle`, `simpleCopyLegal`, `a11y`. **Risk low to medium** (admin shares it: admin must opt in on its own route), **size S**.

## 9. Pip's panel (every client screen)
**Files** `C/copilot/*`; launcher in the top bar ("Ask Pip"), panel on the right, full width on a phone; hidden launcher on Pip's own page and `agents/first`. Opens over **campaign pages too**.
**Keep list**: header (Pip, "Using: …", Start again, close); consent gate (what is shared, links, tick, Turn on; changed-since version; "ask the owner" for others); view-as panel; empty state with intro and question chips per screen; earlier messages loading / could not load + Retry; turns (person bubble with files, Pip's answer with lead line, lists, code), thumbs up/down with reasons and note; run header Working / Stopping / Waiting for you with clock and Stop; timeline of thoughts and steps with results and links; "Checked N things" fold; diagnosis card (problem, fix, other checks); proposal card (now / would become, cost, undo, Confirm, Dismiss, expired, refused, red for consequential, short arming wait), plan card (who, when, cost, left out, list with paging, Approve, Change, Cancel, Stop, progress, result), outcome with Download the file or the next screen; script drafts live; opening-a-screen receipt; done receipt with Undo; background job card; charts with Pin to home, Open in, Copy as CSV; filled fields with Undo; disclosure; errors with retry; AI help used up + Add more; "N new messages"; ask box (Enter sends, length counter, paste and drop files, attach button and why not, tray with progress, retry, remove, first-time file notice), Stop / Ask; "Open X?" when work is unsaved; Escape closes (not from an inner layer); Tab is held when full width; focus returns to the launcher; keyboard fit; spoken updates; reduced motion.
**Wrong today**: nearly everything is the same small grey text with a left rule, so a suggestion that needs a decision looks like a receipt.
**What changes**: white panel, hairline, no tinted ground; person's bubble light green; a card that needs a decision (proposal, plan, draft waiting) is one white bordered panel with an amber "Waiting for you" chip; receipts stay plain lines with a green tick; diagnosis red only on the problem. Ask button deep green. No wording changes.
**Campaigns**: with `data-look` on `<html>` the panel stays as today on campaign routes. So the look must be tokens and scoped rules in `C/copilot`, not new markup; new markup would show on campaigns.
**Tests** `copilot` (pins `bg-danger`, `bg-action`, `overflow-y-auto`), `copilotAnswerText`, `copilotAttachments`, `copilotCharts`, `copilotConversation(Sync)`, `copilotDiagnosisCard`, `copilotLiveSync`, `copilotNavigation`, `copilotStartAgainRetry`, `copilotSteps`, `copilotStream`, `planCard`, `actionReceipt`, `pipAnswerRating`, `pipConsent`, `pipEmptyState`, `pipLive*`, `pendingButtonSpinner`, `responsive`, `zIndex`, `phoneSweepW9`. **Risk medium** (shown over campaigns and admin), **size S** by tokens.

---

## 10. Order to convert, and why
1. **Agents list**: small; proves the agent mark, the chip, the summary sentence and the row.
2. **AI help**: smallest with money; proves two panels and the meter.
3. **Agent page frame + What it says**, then **What it notes, Voice, Settings, What it knows, Actions**, one change each. Actions last: its forms are the deepest.
4. **Knowledge**: shares the teach box and questions with the agent page, so after it.
5. **New agent**, then **Meet your agent** together with **Go live** (same `StepScreen` and rail).
6. **Pip's page**, then **Pip's panel** once most screens have the look (until then it would be new over old).
7. The **script editor family** only with Inbound, tokens only.

## 11. Missing from the shared kit
- `AgentMark` (colour + initial, 22/26/36/44px) and `agentColour(id, roster)`. Today there are two private marks: `AG/first/AgentTakingShape.tsx:152` `Monogram` (also `AgentOrb` in `LiveStage.tsx:39`) and `calls/[callId]/TranscriptCard.tsx:341` `AgentMark`. Merge them.
- A panel: `Section` has no box, `Card` is another thing. Under `data-look`, `Section` at level 2 becomes the panel; a section inside a panel must not become a second one (the agent page nests h3 `Section`s, so a level rule or an explicit `panel` prop is needed).
- `PageHeader` with title as h1, rich summary sentence, actions right; and the switch that stops the top bar's title.
- Two-column page grid (1fr / 372px, stacks under 1024px, right column optionally sticky).
- Filled `StatusPill` under `data-look`, with one map result word to colour.
- A fold panel of our own (title, count, remembered open state, Collapse all), so Knowledge can leave `FoldSection`.

## 12. Decided here (no founder question is needed)
- Agent colour is computed, not chosen by the owner. Letting an owner pick it would need a new field: not proposed.
- The summary says "interested", never "booked", on agent screens: today's read has no bookings.
- "Put it live" is the green button only when something waits; otherwise Try it.
- Dark mode: "Light only" means `data-look` routes ignore the dark class or the dark tokens need a twin. The shell lane should settle it once; 9 places in these folders carry `dark:` or a raw colour.

## 13. Bugs seen on the way (not fixed)
1. **"Review and put live" does nothing.** `PendingBanner` (`AG/panels/publishing.tsx:53`) links to the `script` tab, and it is drawn only on that tab. With no script editor there any more, it should open the header's Put it live dialog.
2. **Trial counts disagree.** A trial agent that is ready is `paused`, so the list says "0 of 1 live" in amber and files it under "Off", while its own row says "On for test calls" in green (`lib/agentState.ts:66` against `AgentBadge.tsx` `liveState`).
3. **Two h1 on `/agents/first`** (`MeetYourAgent.tsx:299`) and on Go live (`GoLiveGuide.tsx:121`): the top bar already draws one.
4. A deleted agent's header builds a ⋯ menu that can never show (`agentHeader.tsx`: items are empty when deleted). Dead code.
5. Action form wording is uneven: "Values it sends" but "+ Add a parameter" (`ParamEditor.tsx:142`); screen readers hear "Parameter 1 static value".
6. Stale comments say the Script tab holds a change and its own Put it live (`publishing.tsx`), and that the top bar's title is enough on every page.
