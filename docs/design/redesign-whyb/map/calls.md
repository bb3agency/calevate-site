# Lane `calls`: calls, call, leads, lead, call-backs, follow-ups, make a call, inbound, numbers, lead sources

Paths below are under `apps/web/src/app/c/[slug]/` unless they start with `components/` or `lib/` (= `apps/web/src/...`).
Read from source on branch ui/colour at e9419a8b7. The "before" folder had no photo of these routes yet, so nothing here was
checked against a photo except the three older ones (`calls.png`, `call.png`, `leads.png`).

Who sees what, for every screen here: members need `calls:read` / `leads:read`. Roles differ by write permission:
`leads:dispatch` (place calls, call-backs, follow-ups; staff do not hold it), `leads:write` (stage, owner, notes, marks),
`org:manage` (lines, numbers, lead sources), `calls:read_raw` (full transcript, recording download, CSVs; owner only),
`agents:write` (save a call as a test). A refused control stays visible, disabled, with its reason on screen
(`RestrictionNote`). View-as (operator) keeps its session through `href()`. Trial sidebar (trial, 0 minutes used) lists only
Dashboard, Your agent, Make a call, Call logs, Pip, Billing (`lib/clientNav.ts` `TRIAL_NAV_PATHS`); the other routes still open by link.

---

## A. THE ONE RESULT MAPPING (use this everywhere, build it first)

Today there are four separate tables: `OUTCOME_DOT`/`OUTCOME_ROW` (`calls/callColumns.tsx:65,81`, 8 kinds, 8 colours),
`LEAD_STAGE_DOT` + `LEAD_STATUS_TONES` (`components/ui.tsx:598,614`), `HEADINGS`/`TONE` (`callbacks/CallbacksScreen.tsx:69,79`),
and words with no colour at all (make-a-call, line calls, leads' last call, insights). Replace with one React-free module,
`lib/resultTone.ts`, which returns a FAMILY; the kit's `ResultChip` draws it.

| Family | Chip (bg / ink), contrast | Bar or dot |
|---|---|---|
| `won` | #def5e7 / #0b6b3f, 5.74:1 | #1fae63 |
| `interested` | #e1ecff / #1f4fb0, 6.29:1 | #3b74e0 |
| `callback` | #fff0cf / #8a5300, 5.61:1 | #f0a92e |
| `lost` | #ffe3e0 / #b3261e, 5.39:1 | #d9463c |
| `other` | #eef2ef / #52635b, 5.64:1 | #d8e1db |

### A1. Calls (`lib/callReview.callOutcome` already decides words and kind; keep it, map kind to family)
| `OutcomeKind` | Comes from | Family |
|---|---|---|
| `hot` | business outcome with `lead_status: hot` (the client's own "booked", "ready to visit", any name) | won |
| `interested` | business outcome with `lead_status: interested` | interested |
| `call_back` | `outcome_tag: call_back_booked` | callback |
| `said_no` | business outcome key `not_interested` | lost |
| `not_connected` | tag `missed`; status `no_answer`, `busy`, `voicemail`, `failed` | lost |
| `transferred` | tag `transferred` | other |
| `hung_up_early` | tag `hung_up_early` | other |
| `neutral` | tag `answered` / `needs_you` with no own outcome, own outcome `contacted`, "Being read", unknown status | other |

Precedence stays as `callOutcome` has it (unknown status, then on the line, then a fact that heads the row, then the own outcome).
The WORD always prints, so "Handed to your team", "Hung up early" and "Answered" stay apart though all are grey.

Not outcomes, so never a result chip:
- **Live** (`live_state: live`): green pulsing dot + "Live" + "On the call" / "Ringing…" / "Dialling…"; `unreported` = grey "Ended — details coming" (`calls/liveRows.tsx:83`).
- **Needs you** and **Call back overdue** (`NeedsYouMark`): amber ink, icon, no fill, beside the chip. Keep: without a fill it cannot be read as the "Call back" chip.
- **Marked done / Marked: needs you** (`FollowUpMark`): a person's mark, icon + word, no fill.
- **Test call**: plain grey word.

### A2. Call insights (`calls/[callId]/InsightsCard.tsx:21`)
converted, promise_to_pay = won. interested = interested. callback = callback. not_interested, do_not_call = lost.
no_decision, wrong_person = other. Words still go through `insightWords(caps)` (business may have no payments).

### A3. Lead stages, including the client's own names
The colour belongs to the stage KEY; the label (`useStageLabel`, `/v1/lead-stages`) is only printed. Never look at the label to pick a
colour: "Installed", "Admission done" and "Goal reached" are all `hot`.
| Key | Family | Mark that tells it apart |
|---|---|---|
| `new` | other | hollow outline chip (nobody has worked it) |
| `contacted` | other | filled grey chip |
| `interested` | interested | |
| `hot` (default "Goal reached") | won | |
| `won` | won | same chip with a small tick |
| `lost` | lost | |
| unknown key | other | prints its own word |

The client's own CALL outcomes (`/v1/call-outcomes`, editor `components/leadFields/CallOutcomesView.tsx`) are coloured by
`businessOutcomeKind(key, lead_status)`, same function in editor and log. Gap: an own outcome can say "hot", "interested" or
"contacted", but not "bad news"; only the key `not_interested` is red. A client's own "Refused" shows grey. Do not guess from the
text; a real fix is an API field, outside this redesign.

### A4. Call-backs (same 7 values in the list, on a call and in a lead)
| status | Word in the list | Family |
|---|---|---|
| scheduled | Waiting (+ due mark "In 25 min" / "Any moment" / "Overdue") | callback |
| scheduled + `held` | On hold | callback, with a pause icon |
| dialing | Calling now | live green (state, not a result) |
| completed | Called | other |
| cancelled | Cancelled | other |
| refused | Not allowed | lost |
| missed | Ran out of time | lost |
| failed | Could not be placed | lost |
Overdue: amber ink + alert icon + word, exactly as `NeedsYouMark` says it on a call.

### A5. The smaller vocabularies
- Owed callers (`inbound/LineCallersScreen.tsx:39`): not_answered = lost; asked = callback; hung_up_early, message = other.
- Line today counts (`inbound/LineToday.tsx:64`): answered = ink; want a call back = amber ink; missed = red ink. Zero stays grey.
- One call being placed (`make-a-call/CallStatusCard.tsx:16`): queued, ringing, unreported = other; in_progress = live; completed = `callOutcome` once read, else other; no_answer, busy, voicemail, failed = lost.
- Follow-up run (`follow-ups/[id]/RunsTab.tsx:24`): goal reached = won; running, waiting, done, stopped = other (the reason is in "Last result"; a run stopped because the person replied is good news, so not amber).

### A6. States of a thing are a different set (agent, line, number, follow-up, delivery)
On / Live / Ready / Working / Accepted / Done = green chip. Needs the owner ("Not live yet", "Last change not live", "Not tested",
"Receives calls only", "Not answering", "Next step") = amber. Stopped / Not working / Turned away = red. Draft, Off, Paused, Setting up, Waiting = grey
(the reference shows Paused grey; follow-up `paused` is amber today and changes).

### A7. Consequences
- `tests/outcomeColours.test.ts` pins "eight kinds, eight colours" and dots at 3:1. That was the founder's wish of 27 Oct 2026; his
  14 Dec choice (five families) replaces it. Rewrite the test: every API value has a family, and the five chips pass 4.5:1.
- `OUTCOME_ROW` (whole row washed in its colour, also 27 Oct) goes: white rows, colour in the chip. Nothing is lost, the chip says it louder.
- Readers of the old tables outside this lane: `LatestCalls.tsx`, `OutcomeSplit.tsx`, `performance/PerformanceCharts.tsx`,
  `CallOutcomesView.tsx`, `StageNamesView.tsx`, admin `HealthSummary.tsx`. CAMPAIGNS uses `StatusBadge` (`CampaignResults.tsx:219`),
  `StatusPill`, `outcomeWords`, `endingLabel`, `outcomeLabel`. So add the new module beside the old exports; do not edit the old ones until no old-look screen is left.

---

## B. TWO THINGS THAT WOULD BREAK CAMPAIGNS OR THE LOOK

1. **The call page is drawn inside campaigns.** `campaigns/CampaignCalls.tsx:105` renders `CallDetailScreen embedded`. Everything under
   `calls/[callId]/` except the back link is therefore also a campaign screen. Token changes are safe (campaigns has no `data-look`), but
   any changed markup shows there. Rule: branch the new markup on the look (one `useLook()` from the same provider that sets the
   attribute), and leave the old branch as it is.
2. **Dialogs, drawers, toasts and Find are drawn in `document.body`** (`components/modalDialog.tsx:54`, `console/drawer.tsx:98`,
   `arc/toast.tsx:269`, `interior/command-palette.tsx:155`, `CopilotDock`). A `data-look` on a page wrapper does not reach them: a converted
   screen would open cream dialogs. Put the attribute on `<html>` per route (set and removed by the client layout from the path), not on a div.

The other direction, `inbound/[lineId]` is built from campaign pieces: `FoldSection`, `FoldGroup`, `JobNotes`, `JobAlerts`, `ScriptSummary`,
`PipGenerateBand`, `PipScriptStatus`, `ScriptVersions`, `SourcePicker`, `TestCallForm`, `TestCallRows`, `jobBack`. Tokens only; no edits to those files.
Also shared out of my folders: `leads/useLeadsLens` (campaign form), `calls/[callId]/transcriptAccess` (campaign test calls), `TranscriptCard`
(`TestCallTranscript`), `CapturedDetails` + `RecordingCard` (first-agent result), `LineStatusPill` (agent page), `PutLineLive` (go-live), `CopyRow` (integrations).

---

## C. THE SCREENS

Common layout unless said otherwise: title and one summary sentence at the top left, main action top right; white panels (1px line, 12px
corners) on #F3F7F4; tables inside a panel with the panel heading; result chip and agent mark as in A. The title is the shell's `h1`
(`ClientTopHeader.tsx`, `clientPageTitle`); a record's own name is the `PageHeader` title.

### 1. Calls: `/c/[slug]/calls`
Files: `calls/page.tsx`, `CallsScreen.tsx`, `callColumns.tsx`, `CallsPhoneList.tsx`, `callSource.tsx`, `liveRows.tsx`, `CallAgain.tsx`, `RetentionLine.tsx`.
Reached from the menu "Call logs", the live-calls item (`?status=in_progress`), dashboard missed calls (`?status=missed&day=&test_calls=false`), an agent (`?agent_id=`), a campaign's results (`?campaign_id=`), a line (`?inbound_line_id=`, also with `day`, `status`).

**Keep list**
- Filters (`CallsScreen.tsx:557-691`): outcome chips Needs you / Call-back booked / Answered / Transferred / Hung up early / Missed (single choice); date range with "Any time" and clear; Both ways / Incoming / Outgoing; Any line or campaign (grouped, shown when there is one, names an archived or missing choice); "We could not list your lines and campaigns."; Handled or not / Not handled yet / Handled; Any call-back / waiting / none waiting; tick "Include test calls".
- Link-only filters shown as removable chips: status (missed, in progress, completed, unanswered, busy, voicemail, failed), agent. Chips for every other filter in use; each removable, "Clear all" when more than one (`:533-552`).
- Tools: Export CSV (only with `calls:read_raw`; Preparing…, Downloaded, error toast), Ask Pip with its prompt.
- Saved views (`savedViewBar.tsx`): picker, "All calls (no view)", Save this view (name, Save, Cancel), "Keep the dates moving", Update "name", Delete view, description line, error, loading word, refusal in view-as.
- Count line with "Showing the N most recent" when more pages, "matching these filters", phone hint "Swipe a call for quick actions."
- "Ring the ones who did not answer" box when outcome = Missed and the person may dispatch (`:724`), its dialog (who calls, what about, promotional only when registered, how they agreed, error) and the plan card after it.
- "Live status paused. Rows update when calls end."
- Row (`callColumns.tsx:272`): name or number (never cut), number beside a name, Live dot and word, Test call, source link (campaign or line, own link above the row link), one-line summary or "Summary on its way" / "Nothing was said on this call" / "No summary for this call" / "No conversation", outcome, Needs you / Call back overdue, Marked done / needs you, length (counts up while live), when. Row is not a link while the call has no page.
- Hover card (`CallPreview`): name, number, line, up to 3 captured details, direction · agent · time, mark.
- Row menu and phone swipe: Call now, Mark (Done / Needs you / No mark), Call back later, WhatsApp, with undo toasts and the "colleague changed this first" warning; none on a live row. Swipe right = call.
- Sorting on Outcome, Length, When; "Sorted within the N calls loaded."; flash on change; Show older calls; live sheen (none with reduced motion).
- States: skeleton; failure notice with retry (rows kept after a failed poll); offline "Your calls did not load."; filtered-empty "No calls match this filter" + Show all calls; true-empty "No calls yet." + Make a test call.
- "We keep recordings for N days and transcripts for N days."
- Filters remembered per tab (`screenMemory`), Pip can read and set 8 fields, read-ahead on hover.

**Wrong today**: three to four rows of filters before the first call; outcome is 13px grey text with a 6px dot and every row is tinted instead; the agent is only in the hover card; no panel, so filters and log run together; nothing says how the calls went.

**Changes**
```
Call logs                                             [Ask Pip] [Export CSV]
42 calls. 5 need you, 9 to call back.
┌ panel ─────────────────────────────────────────────────────────┐
│ [All][Needs you][Call back][Answered]…[Missed]  Any time  Filters ▾   Saved view ▾ │
│ chips of filters in use                                                          │
│ Caller            Agent     Direction/source   Outcome   Length   When   ⋯        │
└────────────────────────────────────────────────────────────────┘
We keep recordings for …
```
- Keep every filter. Only where they sit changes: outcome and dates always out; which way, source, handled, call-back, test calls fold into "Filters · n" (a filter in use always shows as a chip; the `FilterToolbar` fold exists already on phones).
- Summary: from the loaded rows, only when `!hasNextPage`: total, rows with `outcome_tag: needs_you` and no mark, rows with an open `callback`. With more pages: "The 100 most recent calls." No invented total; the API returns none.
- New Agent column: `agent_id` + `agent_name` are already in each row. Direction as a word under or beside the source (`direction` already there).
- Main action: none is truly primary on a log. Export stays secondary; "Call them again" keeps its place and is the filled button when Missed is chosen.
- Live rows: pale green row without the moving band across all columns if possible; the Live dot and word carry it (`tests/liveAnimation`, `callLogLiveRows` pin the sheen; keep the sheen if the founder likes it).

Shared: `DataTable`, `FilterToolbar`, `ChipGroup`, `DateRangePicker`, `SavedViewBar`, `EmptyState`, `LoadMore`, `RowMenu`, `SwipeActions` (campaigns uses FilterToolbar, ChipGroup, calendar, Menu). `callColumns` is the dashboard's too.
Tests: `calls`, `callLogLiveRows`, `liveAnimation`, `outcomeColours`, `listMemory`, `phoneSweepW9`, `consoleFoundation`, `followUpActions`, `responsive`, `a11y`, `workScreensCopyLength`. `calls.test.tsx:330-357` pins `text-warn` and `bg-series-2`.
Risk: medium (dashboard shares the columns). Size: M.

### 2. One call: `/c/[slug]/calls/[callId]` (`?t=<seconds>`)
Files: `calls/[callId]/*` (22 files). Reached from any row, a lead's history (`?t=`), alerts, campaigns (embedded).

**Keep list**
- Back "All calls". Header (`CallHeader.tsx`): live dot, name or number, copy number, Test call; chips Incoming/Outgoing, time, length, agent, source link; person's mark; "Number hidden. Your agent asked for one."; "Forwarding test. Not charged."; "Your own test call…"; "Put through to your phone. Not recorded."; the server's reason a call was not placed.
- Actions: Mark this call, Call back later, Send WhatsApp (3 out on a desktop, 1 on a phone, rest in ⋯) and their dialogs.
- Live call panel with running time.
- Verdict (`CallVerdict.tsx`): heading (amber when it needs a person), reason, "For your business: …", the action, summary (English, or the call's language with "Translating…" / "No English yet."; writing, failed, none, nothing said), Goal (verdict, aims, reason), Next step + note, Call back (time, overdue, who booked it, refusal reason, next try, Move, Cancel call-back with dialogs).
- `CallBackAction.tsx`: Call back now (or disabled with reason), "Your agent picks up where this call stopped.", refusal sentence, fix button, Open the lead, loading, error.
- "The AI notice did not play" + Tell us (`DisclosureNotice`).
- What they told you: values, "No longer asked", "From your list / leads", quoted unlisted answers + note, check-this notes, "Not mentioned" list, "Unclear, worth a check", could-not-read line, pending line, none-given line.
- Team notes: list, author, time, edited, "The rest are on the person's page.", composer (count-down, Ctrl+Enter, refusal).
- Who talked more bar; Copy link for your team (hidden in view-as).
- Conversation (`TranscriptCard.tsx`): Show / Hide full transcript, refusal, "Personal details are hidden here." / Full transcript notice, player (Listen, play, back/forward, speed, mute, seek, moment marks, Download, "Private to this page.", expiry retry, errors) sticky above the lines, "There is no recording of this call.", language switch, English preparing / failed / unavailable + retry, bubbles with speaker, time, press to play, playing outline, "Caller spoke over this part.", moment tags; four empty sentences. Own scroll panel from `page-lg`, focusable region, follow-along.
- What it came to (insights: outcome + why, objections, problems, next step); How the call went (client: wait, lookups; operator: all figures, problems, turn table); Where the call got to (steps, state, Show where); What went wrong (rows, Show where, Fix in script, Show all, our-speech line); Key moments (press plays, active row, "~ means about"); Make this call a test (Pip + form); A second reading (folded).
- Each block has its own error boundary; load skeleton; failure + retry; "Couldn't load this call" + Back; a failed poll keeps the call on screen.

**Wrong today**: how the call ended sits top right in plain amber text while the top left is empty chips; nothing is coloured by result; nine right-hand blocks with equal weight and no edges; cream fills everywhere; the one action is below the fold on a laptop.

**Changes** (new look only, see B1)
```
← All calls
Suresh  [Call back]                       [Call back now] [Mark] [Later] [WhatsApp]
+91 … ⧉ · Incoming · 14 Dec, 2:46 pm · 3:12 · [S] Asha · Front desk line
┌ Conversation (scrolls) ───────────┐ ┌ How it ended: reason, summary, goal, next step, call back ┐
│ player, language, bubbles         │ ├ What they told you ┤ ├ Team notes ┤ ├ How the call went … ┤
└───────────────────────────────────┘ └ each its own panel, same order as now ────────────────────┘
```
- Result chip beside the name (words from `callOutcome`, same as the log). The verdict heading stays; no second chip there.
- Summary sentence under the name = the verdict's reason, already read. "Call back now" moves up to the top right as the one filled button when eligible; when not, its reason stays in the verdict panel as now.
- Agent bubble and `AgentMark` take the agent's colour; caller bubble white with a line. Talk bar: agent colour against grey.
- Moments: attention amber, next step green, said grey (as today).
- Keep the reading order and the `id="call-verdict"` focus target.

Shared: all of `calls/[callId]/` with campaigns (embedded), `CallAudioPlayer`, `ButtonGroup`, `Section`, `Disclosure`.
Tests: `callDetail`, `callReview`, `callInsights`, `callMistakes`, `callQualityCard`, `callSteps`, `callAssist`, `callDetailPolling`, `recordingPlayback`, `recordingDownload`, `testCallRecording`, `stepOutcomeWriting`, `campaignLive`/`campaigns` (embed), `a11y`.
Risk: HIGH (campaign embed, measured scroll height, audited recording). Size: L.

### 3. Leads: `/c/[slug]/leads` (`?status=`, `?campaign_id=`, `?follow_up=`)
Files: `leads/*` (20). The label may be "Leads" or the account's own noun (`useLeadNouns`).

**Keep list**
- Search (name or last digits, `/` focuses it, 60 characters), question box (Enter runs it, 2000 characters, example in the business's words), Columns n/n (tick list, Show every column, Back to the usual columns, unavailable reason), Export CSV with ⓘ, tooltips and on-screen refusal (role, question in force).
- Stage filter with a count each (— when unknown), dots, own stage names; a select on a phone.
- Table / Desk switch (remembered), Ask Pip (wording changes with ticks), total with scope words and ⓘ.
- "One campaign's leads" chip + Show all.
- More filters (opens itself when in use, "· n in use"): Assigned to me, operator line, Came in, Last called, Last call, Direction, Handled, Call-back, Test calls, Detail contains (up to 5, removable), captured-answer facets with counts and "· retired", fields-not-shown line, Clear these filters, saved views with the stale-field notice.
- Question banner "Best matches for …", "There may be more.", ⓘ, Clear question.
- Refusal line for no `leads:write`.
- Bulk bar: page and whole-list selection sentences, count, change stage / owner, Review, dialog with typed count from 25 rows, result summary with failures by name, plan card, count-failed line.
- Add to campaign (loading, none waiting + Create, picker, confirm, result + Open the campaign, Dismiss); Run a Follow-up (picker, confirm, batches line, result), "Tick the leads to start the Follow-up for."
- Table columns are the server's: name (link, inline edit with Enter/Escape, Saving…, "Called 3 times"), phone, what they want, next step, last call (links, amber when it needs a person), stage (select + who set it), owner select (left / unassigned / unavailable), source, calls, created, updated, any captured field; select boxes; Call with AI; ⋯ menu (follow-up actions, Open lead, Open the last call, Copy phone number). Pinned name, sort, partial note, row failure text, spoken arrival line.
- Phone list: name, number, reason, captured line, outcome or stage, time, stage, swipe actions.
- Desk: six columns with counts, drag or select to move, cards (name, last outcome, want, next, stage select, Moving…, failure), "Nobody here.", See all n in the table; one column at a time on a phone.
- "Calls go from [agent]", "Checked first: do-not-call, hours, consent."; could-not-load sentences.
- "Showing 1–100 of 1,240 people at …" and page numbers.
- States: skeleton, failure, filtered-empty, question-empty, true-empty; a page that lost its rows steps back.

**Wrong today**: two search boxes, stage strip, view switch, Pip, count and a fold stacked before a row; seven equal grey segments with 6px dots; stage in the table is a bare select, so the column does not read by colour; last-call result has no colour; agent picker is under the table, out of sight.

**Changes**: title; summary "**1,240 people**. 86 interested, 31 at Goal reached." from `total` and `status_counts_matching_search` (own stage names; hidden while unknown). Top right: Export CSV and Ask Pip secondary; no filled button unless rows are ticked, then the bulk bar's. One panel: search + question + Filters · n + Columns; under it the stage tabs, each a small coloured chip with its count; then the table. Stage cell = chip that opens the same select (the select stays a real `<select>`, styled as its chip). Last call cell gets the result chip before its headline (`last_call_outcome`, `last_call_business_outcome_label` are read; see the gap below). Desk: column heads tinted in the stage family.
Gap: `LeadOut` has the last own-outcome LABEL but not its `lead_status`, so an own outcome cannot be coloured here; show its word in a grey chip and colour only tag facts (missed, call-back booked). Colour by own outcome needs a new API field.

Shared with campaigns: `useLeadsLens` (logic only), SegmentedControl, SearchField, Pagination, StatusBadge.
Tests: `leads`, `leadColumns`, `leadsBulk`, `leadsDeskNotesFind`, `leadsFilterScope`, `leadsPaging`, `leadsReview`, `leadRowEdit`, `addToCampaign`, `leadsExportEncoding`, `stateDots`, `responsive`, `plainCopyKnowledgeLeadsIntegrations`.
Risk: medium (dense, many writes). Size: L.

### 4. One lead: `/c/[slug]/leads/[leadId]`
Files: `LeadDetailScreen.tsx`, `LeadCallPermission.tsx`, `LeadCaptured.tsx`, `LeadTimeline.tsx`, `leads/LeadNotes.tsx`.

**Keep list**
- Back "All people"; name or number, stage, "Set by your team / Set after a call"; number + copy; chips source, calls, updated.
- Actions: Call now, Mark, Call back later, WhatsApp, Open the last call; why a call is held, in words, + Set up an agent.
- Next step; Last call headline.
- **Permission to call** (`LeadCallPermission.tsx`, new): one line, five answers: On your do-not-call list (+ Do-not-call list link); permission ended on a date; Agreed to calls, date; Said no to calls; No permission yet. "They agreed" button (disabled + reason without `leads:dispatch`), and nothing at all when it decides nothing. Dialog: How did they agree (On a call only when there is one; website form; signed paper form; WhatsApp), Which call, the proof fields each requires, error on each field, server refusal, Cancel, Save, toast "Saved. You can call them."
- Captured details, quoted unlisted answers, "No longer asked", "Not mentioned", none yet, own failure.
- Stage and Owner selects with Saving…/Saved, failure toast, refusal, team-failed notice.
- History: count, note composer, icon per kind, title, detail, time, who, Open the call / Written from the call, key moments that open the call at that second, note edit / remove with confirm, Show earlier history, empty, own failure, operator line.
- Skeleton, failure, "Couldn't load this lead" + Back. Pip may set the stage.

**Wrong today**: one long column split by hairlines; stage said twice (pill, select far below); permission, which decides whether the Call button may be used, is a grey line lower down; the right half of a wide screen is empty.

**Changes**: two columns. Left: "What we know" (captured) and History. Right: "Where this stands" panel with stage select in its chip colour, who set it, owner; "Permission to call" panel directly under it: Agreed green, Do not call / Said no red, No permission yet / ended amber, with the button. Top: name + stage chip, summary sentence = next step, else last headline, else "Called 3 times."; filled button = Call now (already first in `headerActions`), disabled with the reason beside it.
History icons: call grey, stage change in the stage family only if the server sends the stage (it does not; leave neutral), note amber.

Shared: `Timeline`, `ButtonGroup`, `StatusBadge`, followUpActions. Campaigns: StatusBadge.
Tests: `leadDetails`, `leadCallPermission`, `leadsTimeline`, `leadsReview`, `leadsDeskNotesFind`, `followUpActions`. Risk: medium. Size: M.

### 5. Call-backs: `/c/[slug]/callbacks`
File: `callbacks/CallbacksScreen.tsx`; dialogs `components/calls/callbackDialogs.tsx`.

**Keep list**: sentence "Calls your agents promised to make."; "Checked first:" Do-not-call list, Calling hours, Your credit (compliance, always visible); How it works (6 lines); refusal; Upcoming / All; count ("200+" at the cap, "still to come"); rows: number, time asked for, due mark (recounts every 30 s), status, server explanation, note, "Booked by the Follow-up X" link, Open lead, Open call; Move, Cancel, Cancelling…, "Too late to stop", settled time; tick boxes and bulk bar (Move, Cancel them); move dialog with allowed slots; cancel dialog "Nobody tells them."; bulk result with reasons; two empty states with Show all / Turn on in Agents; skeleton; failure; Pip view switch.

**Wrong today**: every row looks alike, overdue included; opens on All, mixing finished ones with the ones still to act on; status and its reason are a paragraph in the middle; phone number only, no name (API sends none).

**Changes**: summary "**6 call-backs** still to come. 1 is overdue." from the rows (scheduled, `dueSoon`), "+" at the cap. One panel with the Upcoming / All switch in its head; table Who · When · Status chip + explanation · Booked by (agent mark: `agent_id` is in the row, the name needs `useAgents`, a list other screens already cache) · Move / Cancel. The checks line and How it works go under the title as one quiet line each. No filled button, nothing to create here. Default view stays as it is (a behaviour, not looks).
Needs an API field to show a person's name; today "Open lead" is the way. Flagged, not planned.

Tests: `callbacksAccess`, `callbacksChange`, `callbackInvalidation`. Risk: low. Size: S. Best first table screen.

### 6. Follow-ups: `/c/[slug]/follow-ups`
Files: `FollowUpsScreen.tsx`, `Starters.tsx`, `followUpCopy.ts`.

**Keep list**: New Follow-up (opens Pip with a prompt; only with permission); refusal; refusal of the whole screen without `leads:read`; table Follow-up link, Starts when, Status (Not published / On / Paused / Off), "Changes not published", Running now, Reached goal 30 days, sorting; Ready-made list (name, description, trigger · steps, Making it…, one press only), locked ones with Set up an agent that calls / Connect WhatsApp, "Calling a list once? Use a campaign"; empty, skeleton, failure, own failure of the ready-made list.

**Wrong today**: status is small grey text; "Not published" and "Off" look equal; ready-made cards have the same weight as the table.
**Changes**: summary "**2 on**. 14 running now, 6 reached the goal in 30 days." summed from `counts` (runs, not people). Filled button New Follow-up top right. Panel 1 the table with chips (On green, others grey, "Changes not published" amber word); panel 2 Ready-made as plain rows.
Tests: `followUps`, `stateDots`. Risk: low. Size: S.

### 7. One follow-up: `/c/[slug]/follow-ups/[followUpId]`
Files: `FollowUpScreen.tsx`, `PublishPanel.tsx`, `StepsTab.tsx`, `StepEditDialog.tsx`, `RunsTab.tsx`, `ResultsTab.tsx`, `conflict.ts`.

**Keep list**: back; name, status, "Starts when: …", Published date; Pause / Resume / Turn back on / Turn off + confirm with consequence (different for "Call new leads"); refusal; publish panel (not published / changes not published, problems that open their step, Publish); Ask Pip to change it; Start for leads (manual and on only); tabs Steps, Leads, Results; steps with icon, branch words, indent, "Stops here", "Then:" jump, problem lines, ⋯ (change the wait, message, who calls, remove); dialogs with limits and Telugu/Hindi digits; runs (lead or "Unnamed lead" / "Lead being added", where they are, next time, last result in words, started, status, Stop + confirm, Show more); results (started, finished, reached goal, per-step table); colleague-changed toast; empty, skeleton, failure in each tab.

**Wrong today**: the green 2px publish box outweighs everything; actions in three places; steps are grey text with a hairline, so the journey does not read as one.
**Changes**: title + status chip, sentence "Starts when a new lead arrives. Published 12 Dec."; filled button = Publish while there is something to publish, else Start for leads if manual, else none; state buttons beside it. Publish notice becomes an amber panel with its problem list. Steps in one panel, step icons stay grey so that only a row with a problem is coloured (amber). Run and result chips per A5; "Reached goal" figure green.
Tests: `followUps` (30 cases, 7 look at markup). Risk: medium. Size: M.

### 8. Make a call: `/c/[slug]/make-a-call` (`?lead=`, `?call=`, `?agent=`, `?when=later`)
Files: `page.tsx`, `MakeCallScreen.tsx`, `CallStatusCard.tsx`, `RecentOneCalls.tsx`.

**Keep list**: refusal for members who cannot dispatch; form: number (+91 shown unless "+" typed), name, or the person with Someone else / Enter a number instead; agent select, hint, loading, failure, "No agent can place calls yet." + Set one up; why (example in the business's words); anything else; Now / At a time with day and slot; "Your agent picks up where the last call stopped."; why it cannot be called back; gate refusal in the server's words + Book it for {time} / Read and accept / fix button (wallet icon for money); field errors; "Do-not-call, calling hours and credit are checked first."; Call now / Book the call; booked box + Cancel it + Make another call; live card (word, Ringing / Talking / Ended bar, could-not-check line, call-back number, See / Open the call); Booked for later + Move or cancel; Recent calls you made (name, agent · time, outcome); their loading, failure, empty.

**Wrong today**: recent outcomes are black words; form and lists use three border styles; the live card's result is not coloured when it ends badly.
**Changes**: two panels. Left form, the filled button at its foot (this is the page's action, so nothing top right). Right: Booked for later (amber time chips) and Recent calls (agent mark, result chip by `callOutcome`). Sentence stays. Live card ends in the result's colour.
Tests: `makeACall`, `followUpActions`, `paperworkResolver`. Campaign pieces used: `blockerCopy.fixDestination`. Risk: low. Size: S.

### 9. Inbound: `/c/[slug]/inbound`
Files: `InboundListScreen.tsx`, `LineToday.tsx`, `lineStatus.tsx`.

**Keep list**: sentence; New line (disabled + reason); form Whose voice answers? / Start the line / Cancel / make-an-agent-first / errors; rows: status (Live, Last change not live, Not live yet, Draft), name, voice, today's answered · want a call back · missed as links, "No calls yet today.", "Today's calls did not load.", numbers or "No number yet", Call back n, Open; empty, skeleton, failure.

**Wrong today**: two or more filled buttons (New line and one per row); status above the name in grey; today's counts are one grey sentence.
**Changes**: summary "Your lines answered **12 calls** today. 3 callers want a call back, 2 were missed." summed over `useInboundToday` lines (omitted while unread). One panel, row = agent mark (line has `agent_id`, `agent_name`), name + state chip, numbers, three counts in ink / amber / red, Call back n as a bordered button with an amber count. Filled: New line only.
Tests: `inbound`, `inboundToday`. Risk: low. Size: S.

### 10. One line: `/c/[slug]/inbound/[lineId]` (`?from=`, `#line-…`)
File: `InboundLineScreen.tsx` (1,097 lines). It has no tabs: 13 folding sections on one page, each remembered, with Collapse all / Expand all. They are the same coloured folds as campaigns.

**Keep list**
- Back (to the list or the agent that opened it), name editable in place, state, Put it live (not live, or last change waiting), today's counts, Call back n, refusal, "script needs fixing" with Let Pip fix it / Show me.
- Voice (agent select, saved-not-live refusal). What this line is for (text, Save, Cancel, Edit, show more, unsaved guard). Files and notes (picks, search, count, removed ones + Clear them, Save, Cancel, empty). Script (Let Pip write it with its reason, live draft, stop, failed + Try again / Dismiss, review part by part, left-out notice, disclosure, editor, checks unread, changed-elsewhere, summary, Edit script, rehearse, put back, Versions, Live since). What it notes (full editor, import, suggestions, Set alerts). Alerts (who hears, ticks, Save alerts). Actions (switch each, none yet + Set up actions, link to change). Outside hours (week, Change opening hours, Call back missed callers switch with its four states, do-not-call line). Numbers (list, Not answering, Check your numbers, voice is off + Open, put live / write the script, Add a number: pick, "It moves from X", errors, Verify your business). Test call (first words player, saved numbers, own-number tick, Call me, paused, rings-from line, earlier test calls with play, end, open). Calls taken (latest 50: time, ending, length, All its calls). Improve (where callers leave, opening loss, refusals, mistakes, test call review, Give callers time). Archive (blocked reason, confirm).
- Each section's own loading, failure, ⓘ, hint, aside. Hash opens and scrolls to a section.

**Wrong today**: 12 of 13 cards open by default, so it is very long; every fold has its own edge, title and icon colour, which on this page competes with state and result colour; calls taken shows endings as grey text.
**Changes, keeping the founder's folds**: I keep the folds, their order, colours and memory (memory note: campaign folds are never flattened; this page shares them). With the new tokens the same 13 tones re-tint for free. Title row: name, state chip, Put it live filled; sentence = today's counts; Call back n bordered (amber) so there is one filled button. Calls taken: `ResultChip` per row. Not doing tabs: it would hide sections that are open today.
Gap: `LineCallOut` has only `outcome_tag` and `status`, so an own outcome reads "Answered" here while the log says "Wants to buy". Needs a field; until then colour only what it knows.
Shared with campaigns: nearly all of it (section B). Change only this file and tokens.
Tests: `inbound` (31, 13 read markup), `inboundToday`, `unsavedGuard`, `scriptDraftKeepRefused`, `improveCards`, `scenarioSayAndOutcome`. Risk: HIGH because of sharing, low if tokens only. Size: M.

### 11. Call them back: `/c/[slug]/inbound/[lineId]/callers` (`?show=missed|asked|message`)
File: `LineCallersScreen.tsx`. **Keep list**: back to the line; title; sentence + ⓘ; Everyone / Missed / Asked for a call back / Left a message; rows: name or number, number, reason, time, "rang 3 times", Calling now / Call-back booked {time} / Call back (or disabled + reason); All its calls; loading, failure, nobody waiting, nobody under this filter.
**Changes**: summary "**7 callers** from the last 7 days are still waiting." (`callers.length`); one panel; reason becomes the chip (A5). Filter chips get counts (from the same list). Tests: `inboundToday`. Risk: low. Size: S.

### 12. Phone numbers: `/c/[slug]/phone-number` (`?section=existing`)
Files: `PhoneNumberScreen.tsx`, `NewNumber.tsx`, `OwnNumbers.tsx`, `NumberAssignment.tsx`, `AddCallLine.tsx`, `CallingNumberConfirm.tsx`, `ExistingNumber.tsx`, `SpamLabels.tsx`, `components/forwarding/*`. Campaigns also uses `AskForMoreLines` (`components/callLines`): tokens only there.

**Keep list**
- Switch From WHYB Voice / Your existing number.
- Moving to a new number: Step n of 4, each step's lead, button, "keeps working" line, certificate upload with progress, From us note, forwarded lines to move, My callers have it + confirm.
- Getting one: trial lock; Ask for a number; Need another number? Contact us; the credit-first journey; verify → details → buy with all states (with review team, rejected note, needs GST, not on sale); city, digits, Show numbers, prices, Buy dialog (price, agent, calling-number statement, every refusal sentence, Top up, See the new price / what is still free), bought notice with the line that answers it.
- Your numbers, per number: number, state (Calls stopped, Registration in progress, No agent yet, {agent} is off, Old number, Setting up, Receives calls only, Ready), what it does, Switch on link, held notice with release date + Add credit (money and permanent loss: verbatim), Not confirmed as a calling number + statement, agent select + Save or its line + Change in Inbound, refusals with their way out, Release + permanent-loss confirm.
- Calls at once (count, on a call now, ask for more in all its answers, Add a line, price line); Ask callers to save your number; If callers see "Suspected spam".
- Existing number: per line the quiet-3-days notice, four facts, calls mode + Change form, caller-number and two-at-once findings, codes for your phone (and to switch off, unconfirmed codes), test panel and results, things to try, Stop using + confirm; Add another; empty state.

**Wrong today**: numbers, shopping, capacity and help have the same weight in one hairline column; a number's state is a grey dot; the agent on it is a select, not a face.
**Changes**: summary "**2 numbers**. 1 ready, 1 not answering. 2 calls at once." from the rows and `useMyCallLines` (both read today). Each number one panel: number large, state chip, agent mark + what it does, then controls. Filled button: none at rest; the journey's own step when a number is being got (Buy, Verify, Add credit). Held number panel red.
Tests: `newNumbers`, `ownNumbers` (46), `forwarding`, `workScreensCopyLength`, `a11y`. Risk: medium (money, release for good). Size: L.

### 13. Set up the existing number: `/c/[slug]/phone-number/existing-number`
Files: `ExistingNumberScreen.tsx`, `components/forwarding/ExistingNumberGuide.tsx`. **Keep list**: title, hint, Why, back; refusal; need a WHYB Voice number first; already done + settings; the guide: number (validity), line kind, network, mode, ring time + ⓘ, review, ownership tick, Skip for now, then codes, test, Done.
**Changes**: one panel for the step flow, filled button is the step's own. Also redirected from `/setup/existing-number`. Tests: `forwarding`. Risk: low. Size: S.

### 14. Leads & hours: `/c/[slug]/lead-sources`
Files: `LeadSourcesScreen.tsx` and 14 more in `lead-sources/`.

**Keep list**
- Add source (disabled + reason); refusal; switch failure.
- How fast we called (only with `calls:read`): 24 hours / 7 / 30 / 90 days, typical wait, within a minute, never reached, waiting now, fast-vs-later lines, by-source table, Download, other-sources note, empty, failure, ⓘ.
- Waiting for you: held leads, who will call, Call now / Don't call, none, failure.
- Where leads come from: logo, name, Details (id, key end), old-secret-until line, unread Meta leads, Called by (agent + Change; nobody calls them + Turn on / Choose an agent, amber), Receiving switch with undo, Send test lead, Copy address, ⋯ (Meta setup, fields, new secret / address); empty, failure.
- How new leads are called: trial notice, follow-up off notice, When to call (hours, days, holidays), after hours (4 choices), call-backs (default days, grace), answering machines, Always applied; Save, Undo changes, problem, saved-to-n-agents line.
- Recent deliveries: source, sender's id, outcome, problem, recoverable, retries, last seen, count, empty, failure.
- Drawers: add (3 kinds, portals, field names, consent sentences, Meta secret), issued secret shown once, fields and what the form is, rotate with grace, Meta setup and recovery, test lead with each check.

**Wrong today**: five sections of equal weight in a 4-column width; the two facts that need action (nobody calls these leads, leads waiting) are small amber text; `Card`, `Section` and bare `h2` mixed.
**Changes**: summary "Half your new leads were called within **40 s** this week. **2** are waiting." from `useSpeedToLead(7d)`; without `calls:read` or leads, today's sentence. Filled: Add source. Order kept; Waiting for you becomes an amber-headed panel when not empty. Source rows: "nobody calls them" as an amber chip + its button. Speed "Never reached" in red ink, Interested column in blue ink. Deliveries chips per A6.
Tests: `leadSources` (58), `heldLeads`, `plainCopyKnowledgeLeadsIntegrations`. Campaigns shares none of these files. Risk: medium (secrets shown once). Size: M.

---

## D. ORDER TO CONVERT

0. Kit and section A (`resultTone`, `ResultChip`, `AgentMark`, look on `<html>`, `useLook`).
1. **Call-backs**: one small table, uses every family, no campaign reader. Proves the kit.
2. **Follow-ups list**, **Line callers**, **Inbound list**: same shape, low risk.
3. **Make a call**: form panel + lists.
4. **Calls**: the reference's "Latest calls" at full size. Do it with the dashboard (same columns).
5. **Leads**, then **One lead**.
6. **Leads & hours**, **Phone numbers**, **Existing number**.
7. **One follow-up**.
8. **One line**: tokens and header only, after the fold tones are re-tinted once.
9. **One call** last: campaign embed, needs the look branch and before/after photos of a campaign's Calls section.

## E. MISSING FROM THE SHARED KIT
- `ResultChip` (family + word + optional icon) and `StateChip`, beside `StatusPill` (campaigns keeps the dot pill).
- `AgentMark` (speech-corner square, initial, colour by agent ID not name; `Avatar` in `ui.tsx:569` is a green circle). One owner for the colour list. White text fails on the mock's green (2.88:1) and orange (3.19:1): use darker fills, e.g. #14804a and #b9501a, checked at 4.5:1.
- `PageHeader` summary slot with bold figures, and the page action beside the shell title.
- `Panel` look for `Section` (title row, body, optional footer) under `data-look`.
- `DataTable` without its outer hairlines when inside a panel.
- A `Select` that can wear a chip's colour (stage cell), still a native select.
- Chart bars: mock's amber (2.02:1) and grey (1.34:1) on white miss 3:1. Keep the number beside each bar, or darken.

## F. QUESTIONS FOR THE FOUNDER
None blocking. Decided here: five result families replace the eight colours and the tinted call rows of 27 Oct; "Lost" is red; the line page keeps its folds; Call-backs still opens on All.

## G. BUGS SEEN (not fixed)
1. The dashboard's "missed calls" link uses `?status=missed`; "Call them again" shows only for the Missed outcome chip (`CallsScreen.tsx:724`), so people who come from the dashboard never see it.
2. `LeadSourcesScreen.tsx:59,237` reads the agents list only to pass `agents` to `CallingPlan`, which never uses it: a wasted request.
3. `LineCallOut` carries no business outcome, so a line's "Calls taken" and the call log name the same call differently.
4. Two filled buttons at once: Inbound list (New line + Call back on each row); line page (Put it live + Call back n).
5. `StatusBadge` gives `hot` the warn tone and a green dot (`components/ui.tsx:602,618`); harmless now, wrong if the tone is ever drawn.
6. `CallbacksScreen.tsx:138`: the comment for `VIEWS` sits above `CHECKS`.
7. `mock.html` writes "Missed" for a call the agent did not take; the log uses that word for any call that did not connect. Keep the log's meaning.
