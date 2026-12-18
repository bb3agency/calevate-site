# Map: lane `admin-ops` (every admin page except Clients, New client and the tenant pages)

Read from source on `ui/colour` at e9419a8b7. Paths are under `apps/web/src/app/admin/` unless they start with `src/` or `tests/`.

## 0. True for all of these screens (read once)

**Who and how.** Admin realm only: no trial, paying or view-as variants. Entry is the left menu (`adminNav.ts`) or Ctrl K
(`AdminCommandPalette.tsx`). An entry the account lacks permission for is drawn locked with its reason
(`layout.tsx:205`), except Platform configuration and Voice comparison, which are hidden (`hideUnlessAllowed`).
The URL still opens them, and then the screen draws its own refusal. Both must survive.

**Shell facts that decide the plan**
1. **The page title is NOT in the page.** `layout.tsx` `TopHeader` prints the `h1` (the menu label) in the top bar. Each screen's
   `PageHeader` is mounted with no title, only the description and actions. So "big title, one summary sentence under it, main
   action top right" needs the admin shell to change first: on a converted route either the bar drops its `h1` and `PageHeader`
   prints it, or the bar takes the summary and action. Do it by route, in one place, before any screen here.
   Detail screens (`[engine]`, `[sampleId]`) already print their own `h2` title under the shell's `h1`.
2. **Drawers, dialogs and toasts render through a portal to the body** (`console/drawer.tsx:98`, `modalDialog.tsx:54`,
   `arc/toast.tsx:269`). A `data-look` on the page wrapper does not reach them: they would open in the old cream. Set `data-look`
   on `<html>`/`<body>` from the route, not on a wrapper. The same route check keeps campaigns on the old values.
3. **Refusal and failure copy is verbatim.** Permission refusals (`RestrictionNote`, `WithheldPanel`), "could not be read, this is
   not an empty list" sentences, typed confirmations and every attestation sentence are product rules. Move, never shorten.
4. **Most screens declare a copilot surface** (`useCopilotSurface`) with facts Pip reads; some let Pip set a filter. Invisible,
   but part of the contract.
5. MFA gate, step-up prompt, idle modal, offline strip, attention bell and Pip dock come from the shell, not from this lane.

**Shared pieces.** `ADMIN_PAGE` (max-w-3xl), `ADMIN_PAGE_WIDE` (max-w-5xl), `HAIRLINE_LIST`, `LIST_HEAD`, `PagedRows`, `SavedNote`
come from `src/components/admin/kit.tsx`. **Admin's campaign tab imports that file too** (`tenants/[tenantId]/campaigns/CampaignsScreen.tsx`,
`CampaignSetup.tsx`): the constants must keep their old values; the new look gets its own rule under `data-look`.
Also used under the client campaign screens (number of files importing it there): `components/ui` 45, `arc/feedback` 31, `console/section` 12,
`confirmDialog` 7, `console/statusPill` 5, `console/pageHeader` 4, `console/infoTip` 4, `interior/segmented-control` 4,
`console/emptyState` 3, `fileDrop` 2, `console/metric` 1, `console/checklist` 1, `arc/menu` 1.
Not imported there directly: `console/dataTable`, `console/settingRow`, `console/drawer`, `console/settingsLayout`.

**Colour rule for this lane.** One mapping, from the tones the code already has:
`ok` green (done, live, won, working), `warn` amber (our turn, due, needs a look), `stop` red (broken, refused, late, halted),
`info` blue (sent, in progress), `neutral` grey (scheduled, finished, the client's turn). The dot-and-word pill becomes a soft filled chip.
A coloured left bar on a row goes away: the chip carries the state. Filled buttons turn from navy (`bg-action`) to #00603B by token.

**Layout rule.** Today content stops at 768 or 1024px and leaves the right third empty at 1440. New look: white panels on the cool
canvas, full content width, one list or table per panel, label/value facts in a narrower side panel where there is one.

**Tests.** `tests/a11y.test.tsx` mounts every route here (heading order, names). Copy guards and `surfaceStatesGuard.test.ts` read
the source text. The named tests mostly find elements by role and text, so moving blocks is safe; renaming or re-levelling headings is not.

**Before-photos to redo.** `admin_payments.png`, `admin_qa_sampling.png` and `admin_ops_whatsapp.png` were taken while still loading (about 6 KB,
skeleton only). `admin_ops_engine_0190….png` used an id as the engine name, so it can only show "There is no engine by this name".
Record again with `/admin/ops/engine/bolna` and `/pipecat`. The config photo uses made-up section and panel ids, so none of the
real panels (rate card, prices, rates, data use, exchange rate) appear: it needs a shaped sample too.
`before.json` did not exist yet when this was written; the keep lists come from source.

---

## 1. `/admin/health`: Client health (`health/page.tsx`)
**Who**: `org:read`.
**Keep**
- Headline "N accounts need attention" / "No account needs attention" (:298); counts "N broken now" (red), "N will break" (amber),
  "N waiting on client" (grey), each only above zero (:163-172).
- "Most broken first. Healthy clients are not listed. Worked out <time>." and its ⓘ, two paragraphs (:145-158).
- Columns Client / What is wrong / Calls, 7d vs prior / Next step; on narrow screens "Calls, 7 days vs prior:" is printed in the row.
- Row: name (opens the client), `/c/slug`, status chip (Broken now / Will break / Waiting on client), on-trial chip; per signal: label, count,
  ⓘ meaning, unknown-signal sentence, "₹used of ₹cap" for the spend-cap signal (:336-356), causes in words (:361).
- Trend: "to vs from", "no change" or down/up N% with an arrow, or the sentence why it is not measured; "Last call …".
- Next step: one link per distinct remedy (Open the account, Their integrations, Approve knowledge, Open calling numbers, per-cause links).
- Loading; error with retry PLUS "The board could not be read… This is not a healthy estate."; empty "Every client looks healthy" with its paragraph.

**Wrong today**: the summary sits apart from the title; three reds per account (bar, chip, every signal); no panel; right third empty; row
hairlines take the status colour (bug B1).
**Change**: summary "**3 accounts need attention**: 3 broken now, 0 will break." from the same counts, then "Worked out" and ⓘ. One white panel:
client with status chip, signals in ink with a small dot, trend, next step as a bordered button. No main action (read only).
**Shared**: StatusPill, InfoTip, PageHeader, EmptyState, NOTICE_BAR. **Tests**: `clientHealth`, `adminCommandPalette`, `copilotCharts`, `surfaceStatesGuard`. **Risk** low. **Size** S.

## 2. `/admin/holds`: Held accounts (`holds/HoldsScreen.tsx`)
**Who**: `org:read`; also from the bell.
**Keep**
- "Accounts that cannot dial until we act. Oldest first." with ⓘ (:98-104).
- "N accounts waiting", "N waiting over a week" (red, only above zero), "Longest wait: …".
- Columns Client / Waiting / Held on / Next step. Row: name link, `/c/slug · plan`, wait chip coloured by wait band with the sign-up time in its `title`,
  every gate with its label and what it blocks, unknown-gate sentence, one link per remedy screen, "Open the account" when a gate is unknown.
- Loading; error with retry and "…This is not an empty queue."; paused/offline notice saying the same; empty "Nobody is waiting on us".

**Wrong**: column heads do not line up with the rows (bug B2); bar and chip say the same thing; the sign-up time is hover only.
**Change**: summary "**3 accounts** cannot dial until we act. The longest has waited **5 hours**."; one panel; grey/amber/red wait chip;
print "signed up <date>" under the wait as well. Remedy as a bordered button. No main action.
**Shared**: as 1. **Tests**: `holds.test.ts`, `heldAccounts`, `deepAuditD1`, `surfaceStatesGuard`. **Risk** low. **Size** S.

## 3. `/admin/kyc-reviews`: Identity reviews (`kyc-reviews/page.tsx`)
**Who**: `admin:tenants`; also from the bell.
**Keep**: description; "Showing the oldest 200. More are waiting…" when the page is full; one row per client, the whole row opens
`/admin/tenants/<id>/kyc`: name, "DigiLocker" or "Document review", ID type (Aadhaar/PAN), "DigiLocker required", "sent <time>"; empty "Nothing is waiting for review."; loading; error with retry.
**Wrong**: facts run together in one grey line; no count; nothing says "Review".
**Change**: summary "**4 businesses** are waiting for a reviewer, oldest first." from `items.length` ("200 or more" at the limit). Columns: business, path chip, ID, required chip (amber), sent, Review button.
**Tests**: a11y only. **Risk** low. **Size** S.

## 4. `/admin/call-complaints`: Call complaints (`call-complaints/CallComplaintsScreen.tsx`)
**Who**: `admin:tenants`; the set-up block only with `platform:config`.
**Keep**
- Row: client name (or id), status chip (Proof owed / Proof refused / Proof sent / Closed, unknown printed raw), "Due <time>" chip while proof is owed (red past, amber inside 48 h, else grey),
  complaint reference, "from A to B", "called <date>", "Refused: <reason>", Open/Close toggle (`aria-expanded`).
- Opened: complaint category; "Consent on file for this number": date, status, purpose, source, "Inside 6 months" chip; "Nothing recorded here. Ask the client…";
  proof upload only while owed: FileDrop (one PDF/PNG/JPEG, 10 MB, hint naming logo, date, number), Send proof, error.
- "Set up": Show the callback address, then value, copy and ⓘ "It holds our callback key…".
- Loading / empty "No complaints." / error / nested loading and error.

**Wrong**: the legal clock (five business days) is grey prose; due date and status are two similar dots; set-up has the same rank as the work.
**Change**: summary "**2 complaints** need proof. The first is due <time>." (rows in `AWAITING_PROOF`, earliest `proof_due_at`, both already read). Panel 1 complaints, due chip leading; panel 2 "Set up" last.
**Shared**: Section, FileDrop, CopyButton. **Tests**: `adminCallComplaints`. **Risk** low. **Size** S.

## 5. `/admin/calling-numbers`: Calling numbers (`calling-numbers/page.tsx`)
**Who**: read `org:read`, write `admin:tenants`.
**Keep**: amber notice "Register these before <date>" with its sentence, only when `alarm` and something is unfiled; per client: name, "Authorised <date> · N to file / all filed";
each number with "Filed <date> · <reference>" or "Not filed"; form when unfiled: a checkbox per number (ticked by default), DatePicker "Filed on (IST)" max today, Reference (200) with hint, Mark filed (needs a number, a date and a reference), refusal reason, error, reset after success; empty; loading; error.
**Wrong**: filed and unfiled numbers look the same; every unfiled client shows a full form with no panel around it.
**Change**: summary "**5 numbers** of 2 clients are still to file." from `clients[].unfiled`. One panel per client: green "All filed" or amber "2 to file" chip; number rows with chips; the form beside the unfiled numbers. Keep the forms open.
**Shared**: DatePicker, NoticeBox. **Tests**: `adminCallingNumbers`, `adminAuditW5`. **Risk** low. **Size** S.

## 6. `/admin/payments`: Payments (`payments/PaymentsScreen.tsx`)
**Who**: `org:read`; acting on disputes and reconciliation needs `admin:tenants`.
**Keep**
- Razorpay set-up: status notice (Taking payments in <mode> mode / Payments are not available, with the reason), key-mode mismatch sentence, Key id (set, mode), Key secret, Webhook secret, Orders; Webhook URL with ⓘ and copy; "Events to tick…" disclosure with the event list.
- Disputes: "Show resolved disputes" checkbox; row: client · amount, status chip, "More evidence asked for", payment id, held amount, reason, respond by; Accept (text, danger; confirm dialog with amount and client, cannot be undone); Contest opens: summary (10 to 1000 characters), evidence type, up to 5 files of 5 MB, "too many" alert, what-is-missing line, Cancel, Contest with evidence, errors; limit line (200); two empty sentences.
- Reconciliation: ⓘ, Run reconciliation now (refusal in its title), five result rows (Checked, Credited late, Refunds recorded late, Unexplained, Settlements), error; "Payment alarms, last 7 days" (code, severity, count, last seen, open), only when there are any.
- Recent payments: button "Load the last three days" (on request, because it is a live read at Razorpay), rows (payment id, status, amount, method, international, client id or "no order record"), limit line (50), empty, loading, error.
- Whole-page refusal line.

**Wrong**: the only urgent thing (a dispute with a bank deadline) is second, after set-up facts; everything is one 768px column; recent payments show a raw client id.
**Change**: summary "Razorpay is taking payments in **live** mode. **1 dispute** needs an answer by <time>." (status and open disputes, both read on load). Order: disputes panel (wide); side column: set-up panel, reconciliation panel; recent payments panel below. Dispute colours as coded: open red, under review amber, won green, lost/closed grey. No header action; Run reconciliation stays in its panel.
**Shared**: Section, SettingRows, FileDrop, ConfirmDialog. **Tests**: `payments.test.tsx` (456 lines). **Risk** medium: money actions and upload. **Size** M.

## 7. `/admin/spend`: Money board (`spend/FleetSpendScreen.tsx`, `VoiceCostModel.tsx`)
**Who**: `billing:read`.
**Keep**
- Description and ⓘ "Suspended and closed accounts are not included."; month picker (IST month) top right.
- Figures: Revenue · month; Our cost (or "Our cost of paid calls"); Trial cost we cover (only when not zero); Margin (red, with "Losing money:" for screen readers when negative); Margin % with "N live clients walked"; AI we absorb with hint; Other costs we absorb (only when not zero).
- Unpriced-rows notice (costs are floors, margins ceilings).
- Table, 12 columns: Client (link to its spend, slug), Plan, Calls, Minutes, Revenue, Our cost, Trial cost we cover, Margin, AI we absorb (+ actions), Other we absorb, Margin %, Not priced; some hide at narrow widths; losing rows tinted red with icon and hidden text.
- "N clients are not in the totals above": link, slug, plan, reason.
- Voice cost model disclosure: live subtitle; vendor plan rows (plan spend, attributed, unused, characters, rate or no-price sentence), "did not publish" sentence; speaking rate, measured and unmeasured versions (pooled, p50, p95, assumed range, per-vendor lines, cost-floor line with its ABOVE warning); own loading and error.
- Loading; error; empty "No live clients this month".

**Wrong**: five to seven equal figures, so margin (the point) has no weight; 12 columns in 1024px; a losing row turns every cell red; places named in prose instead of links (bug B3).
**Change**: summary "**₹12,400 margin** on ₹48,000 revenue in December. **1 client** is losing money." (`paid_margin_inr`, `revenue_inr`, rows with a negative margin). Figures panel with Margin first and larger; full-width table panel; the losing row keeps a red margin cell and a "Losing money" chip; voice cost model in its own panel, still folded as today. Month picker stays top right.
**Shared**: DataTable, Metric, Section. **Tests**: `spend.test.tsx` (1287 lines, 8 structural queries), `formatterGuard`. **Risk** medium: check the row-class and hidden-text assertions. **Size** M.

## 8. `/admin/qa-sampling`: Call quality checks (`qa-sampling/QaQueueScreen.tsx`)
**Who**: `org:read`. Filters live in the URL, so shared links and Back must keep working; Pip can set the status.
**Keep**
- Description and ⓘ (two paragraphs on how calls are picked).
- Work band: "N calls waiting for review" / "Nothing waiting for review" / "Checking the queue…" / "could not be read"; "<client>: X of Y picked calls still to review." or "Across N clients. Oldest week first."; **Start reviewing** (first waiting call under the filters).
- Filters: Client combobox with a hint per client; Show Waiting/Reviewed/All; Verdict select (disabled while Waiting, with its own wording); Week select (keeps an unlisted week).
- "Showing a–b of N"; grouped by week, then client with "X of Y to review, all weeks" / "All reviewed"; row: agent, time, direction, duration, "Pick #n of m from k calls"; Review, or the verdict chip with its time.
- Pagination; "The first N are listed…"; past-the-end line with Go to the first page; dimmed while the next page loads; filtered empty with Clear the filters; true empty with Monday 07:20 IST; error "not an empty queue".

**Wrong**: the work band and the description compete; four filters of different shapes; three heading levels before a row.
**Change**: summary = the work band's sentence; main action top right = **Start reviewing**. One filter row, then one panel per week with the client as a light row header; agent square and name; verdict chips Clean green, Concern amber, Defect red.
**Shared**: Combobox, SegmentedControl, StatusPill. **Tests**: `qaSampling`, `shellNavigation`. **Risk** medium (URL state). **Size** M.

## 9. `/admin/qa-sampling/[sampleId]`: Review a call (`qa-sampling/[sampleId]/QaReviewScreen.tsx`)
**Keep**: back link carrying the queue's filters; title = client; agent · time · direction · duration; "What to check" (4 questions); pick line with ⓘ and seed; notice that personal details are hidden (verbatim); Summary (if any); Transcript (agent and caller distinct), no-transcript state with ⓘ;
aside: verdict radios with meanings, Record verdict, "Pick one to record it." / "A verdict can't be changed once it is recorded.", error; after recording: verdict and meaning, "Follow it up" (agent set-up as the client, the call as the client, Ask Pip) for Concern and Defect only, Next call to review / All caught up / could not be read, Back to the queue; loading; error "cannot be reviewed".
**Wrong**: checks, pick line, notice and transcript stack in one flat column; verdict options carry no colour.
**Change**: left: transcript panel, agent turns on a soft green ground, caller turns plain; right, sticky: "Your review" panel with What to check above the radios; the chosen verdict takes its colour. Record verdict stays in the form.
**Tests**: `qaSampling`. **Risk** low. **Size** M.

## 10. `/admin/announcements` (`announcements/AnnouncementsScreen.tsx`, `AnnouncementForm.tsx`)
**Who**: `admin:tenants`.
**Keep**: "N current or scheduled / past"; **New announcement** (closed with a reason without permission); Current/Past switch; row: tone dot, message, state chip (Showing now / Scheduled / Finished / Ended early), "<Tone word> for <audience>", IST time span, link line; row menu Change / End now (only live rows, only with permission); "The newest X of Y are shown."; empties (current with sketch and action; past); loading; error.
Drawer: live preview in the real strip, message with counter (amber near, red over), link, link label, 4 tones and 5 audiences with hints, client search (one client), Starts/Ends IST, "Nothing has changed yet.", Cancel, Publish now / Schedule / Save changes, unsaved guard, field errors after the first try, failure. End dialog with the message and audience.
**Wrong**: the tone (what clients see) is a tiny dot; the count is faint text.
**Change**: summary "**1 announcement** is showing to clients now, 2 are scheduled." (states in the current list; the past view keeps its count). Tone as a chip (Information blue, Good news green, Heads up amber, Urgent red), state chip at right. Main action = New announcement. The previewed strip keeps the CLIENT look.
**Shared**: Drawer, RowMenu, RadioGroup, AnnouncementBar. **Tests**: `adminAnnouncements`. **Risk** low. **Size** S.

## 11. `/admin/assistant`: Pip (`assistant/page.tsx`, `src/components/copilot/workspace/AssistantWorkspace.tsx`)
**Who**: `copilot:admin`, otherwise a refusal line.
**Keep**: description; tabs Conversation / Activity (`?tab=`, the conversation stays mounted); the full Pip panel; the activity log; navigation from a Pip answer with focus moved to the main area.
**Wrong**: nothing of its own; it inherits the cream.
**Change**: tokens and page title only. The workspace is the client lane's component: convert both at once. **Tests**: the copilot tests, a11y. **Risk** low here, shared with the client page. **Size** S.

## 12. `/admin/operators`: Admin accounts (`operators/*`)
**Who**: super admin (`admin:operators`). Others: menu entry locked, page draws the withheld panel; a labelled skeleton while the check is pending.
**Keep**
- Description; **Add an admin** (closed while unknown); notice "We could not check what you may do here"; after adding: "Setup link sent to …" with two paragraphs.
- "Admin accounts" with ⓘ, count; row: name or "No name on file", "(you)", tier, "Setup link outstanding", "Stays signed in", email, added time, lock line with reason, unknown-tier sentence; menu Change tier (closed with a hint) / Resend setup link / Switch off "Stay signed in" / Revoke access.
- Inline confirm block per action: heading, consequence paragraphs (verbatim), Why, typed confirmation naming the account, action, Cancel, step-up failure; focus goes to the block and back to the row's menu button.
- Add drawer: email, name, tier with can/cannot text and the super-admin warning, why, typed tier word, errors, unsaved guard.
- A failed read shows NO stale rows (security sentence, `OperatorsScreen.tsx:170`); empty "That cannot be right…".

**Wrong**: the super admin's green dot reads as "good", but it means "most power"; the confirm block has no ground of its own.
**Change**: summary "**5 people** can sign in, 2 of them super admins. 1 has not used the setup link." (the same counts Pip gets). One panel of rows; super admin chip amber, admin grey; confirm block as an inset, red only for revoke and promote.
**Tests**: `adminOperators` (1052 lines), `formValidation`, `authnSourceGuards`. **Risk** medium: focus handling, security copy. **Size** M.

---

## 13. `/admin/ops`: Operations (`ops/OpsSurface.tsx` and its panels) — convert late, see the order
**Who**: `ops:manage`. Panels lock with reasons; Vendor deletions, Carrier recordings and Pipecat Cloud disappear without it.
Anchors the strip and other links use: `#engine-health #outbound #slowdown #registration #stuck #vendor-deletions #carrier-recordings #pipecat-cloud #drift`. Keep the ids.
**Keep**
- "Platform-wide switches. Every one applies to every client at once and needs a reason."; status strip of five links (Outbound calling, Protective slowdown, Telemarketer registration, Stuck messages, Engine agents) with its Unknown / zero / not-checked rules (`OpsStatusStrip.tsx`); page error and loading.
- `EngineHealthPanel`: ⓘ; held / failing / Answering; failed in a row, last failure (kind, error, route), last-N-minutes counts with the spike level, hold page, last outage ended.
- `OutboundHaltPanel` (DangerZone): state, reason on record, consequence (halt and resume versions), reason, typed HALT/RESUME, button, lock reason, failure.
- `LoadShedPanel`: ⓘ, current mode with its meaning and reason, mode select ("in force now"), the effect of each mode (verbatim), inbound sentence, reason, typed mode word, button, lock.
- `UnknownStatePanel` in place of the state panels when the state row cannot be read (never offer the switches then).
- `TmRegistrationPanel`: TM/PE glossary terms, Live / Not required notice, four facts, Record a change (status, TM id, date, reason, typed word, Cancel), receipt.
- `OutboxReplayPanel`: loading, unreadable, nothing stuck, stalled, held for a release, held for the bulk worker, deferred, stuck; table by type (cause, last error, count, oldest); what to resend (no default); size sentence; duplicate warning; typed REPLAY; result with the per-run limit; why the button is closed.
- `AuditChainPanel`: run check, pass/fail with the list of breaks, weaker-key note, coverage sentence, time.
- `VendorDeletionsPanel`: waiting list with state chips (6 wordings), drawer (copy message, ids to quote, then ticket number, or answer and proof), answered-lately disclosure.
- `CarrierRecordingsPanel`: list, look at one, delete for good. `PipecatCloudPanel`: agent facts, kept-warm/most-at-once form, sessions with stop, create from a build id, secret set and sync, account check and default region, log lines; "runs on our own server" and "save the key" states.
- `EngineDriftPanel`: ⓘ, four notices (unreadable, never swept, out of sync, all in sync), six-row table.

**Wrong**: eleven jobs in one 768px column at the same weight; the rare-switch forms are as tall as the state they change; amber, red and green rules everywhere; a long scroll to the bottom tools.
**Change**: summary from the strip: "Outbound calling is **running**. **6 messages** are stuck and **3 agents** have drifted." The strip becomes one panel of five linked tiles with chips. Two columns: left the switches (Outbound first, with its red heading and edge; Slowdown; Registration), right health (answering, what it is running). Below: recovery tools, one panel each. **Do not fold the two switches**: in an incident they must be one glance away. No header main action, on purpose.
**Shared**: Section, NoticeBox, TypedConfirmation, DangerZone (only here). **Tests**: `ops.test.tsx` (3558 lines), `opsStatusStrip`, `glossary`, `vendorDeletions`, `opsCarrierRecordings`, `opsPipecatCloud`. **Risk** high: the emergency switch and typed confirmations. **Size** L.

## 14. `/admin/ops/alerts`: Alerts (`ops/alerts/AlertsScreen.tsx`)
**Who**: `ops:manage`. Pip can set the window.
**Keep**: description and ⓘ; red notice "Some alarms that should have emailed did not" with its count; window switch; "Still happening" with ⓘ giving each kind's meaning; tiles Emailed / Needs a look / Noted (zeroes shown) and Window; green "Nothing is happening right now"; truncated line; table Alarm (code opens the drawer; still happening / stopped) / Kind / Times (sortable) / Last seen (sortable) / Email (sent time, not sent in red, not emailed), and the phone version of the row; drawer: kind, where, times, started, last seen, email, what happened, ids, "Copy recording again" per call with its answer; empty with ⓘ; loading; error; refused.
**Wrong**: severity is a tiny dot; "Window" as a tile is not a figure.
**Change**: summary "**2 alarms** are still happening, 1 of the emailed kind." (`openCounts`). Tiles in one panel with severity colours; table panel with the severity chip leading; window switch top right and its value in the table's heading instead of a tile.
**Shared**: DataTable, Metric, Drawer. **Tests**: `adminAuditY8`, `alertsRecopy`. **Risk** low. **Size** S.

## 15. `/admin/ops/healer`: Auto-healer (`ops/healer/HealerScreen.tsx`)
**Who**: `ops:manage`.
**Keep**: Pip mark and description; up to five notices (switched off with link, pages go by email only with the exact reason, held line passed on by the agent itself, unknown paused names, dry-run repairs); tiles Repairs (failed/undone/dry run), Problems that came back, Open problems, Waiting for you, Repairs switched off;
Problems: group · engine, title with ⓘ (meaning, next step, log code), state chip, progress, found/closed times, on the status page, What happened, Pip found, What to do, Ask Pip to fix this / Check again now (with its waiting reason) / Mark as handled (confirm) and the ⓘ explaining the three; status-page notice post, change and remove dialogs; limit line (50);
Post on the status page form; "What Pip can fix on its own" (title, key, On / Always on / Switched off / Tells you only, Does, How it checks, Undo, Limits, Starts when); "What Pip did" (step and outcome words, "by a person", time, detail), limit line; every loading, empty and error.
**Wrong**: up to five amber bars before the first problem; problems, catalogue and ledger have the same weight.
**Change**: summary "**1 problem** is waiting for you. Pip made **12 repairs** in the last 7 days." (`escalated_incidents`, `metrics`). Left, wide: Problems panel; right: figures, set-up notices as one panel, Post on the status page; below: ledger and catalogue panels. "Needs you" amber, "Being fixed" blue, "Just found" grey, "Closed" green.
**Tests**: `adminHealer` (511 lines). **Risk** medium. **Size** M.

## 16. `/admin/ops/reply-times`: Voice response time (`ops/reply-times/*`)
**Who**: `ops:manage`. Pip can set the window.
**Keep**: description and long ⓘ; window switch; "N of M calls with an answer time over target", targets, window, ⓘ with the link to change the targets; partial-read notice; 11 figures, plus 3 more when calls were timed by the providers, each with its hint and warning rule; tables: where the wait goes (by turn detection; by agent), by day, client, agent, voice, call setting, slowest calls; every column with its own ⓘ, sorting and narrow-width hiding; links to the client, its agents, and the call as the client; "A reply over 5 s" and "N model errors" chips; per-table empties; empty-reason copy; loading; error; refused.
**Wrong**: up to fourteen equal figures; eight tables in a row with nothing to jump by; over target only as coloured digits.
**Change**: summary "Callers usually wait **0.9 s** for an answer. **12 of 140 calls** were over target." First panel: typical and slow wait large against their targets, the rest as a compact second row in the same panel. Each table in its own panel; a row of in-page links at the top, as `ops/kit` already does. Over-target cell gets an amber chip. Agent squares on agent rows. All columns stay.
**Shared**: DataTable, MetricRow, Section. **Tests**: `opsReplyTimes`, `liveTopics`. **Risk** medium (wide tables in panels). **Size** M.

## 17. `/admin/ops/reply-speed`: Reply speed by language (`ops/reply-speed/ReplySpeedScreen.tsx`)
**Who**: `ops:manage`. Pip can set the weeks.
**Keep**: description; 4/8/12 weeks switch; Public / Not public notice with the client count and the 100,000-call line; table Week of, Language, Calls, Answered, Usual wait, Slow wait, Average call; loading; error; refused.
**Wrong**: a notice about a public page that does not exist is the first thing read.
**Change**: summary "**8 clients** had calls. Nothing public shows these figures." Amber only when the public flag is on. One table panel, newest week first as today, a stronger line between weeks. **Tests**: a11y only. **Risk** low. **Size** S.

## 18. `/admin/ops/pip-quality`: Pip quality (`ops/pip-quality/PipQualityScreen.tsx`)
**Who**: `ops:manage`. Pip can set both switches.
**Keep**: description and ⓘ (3 paragraphs); Client Pip / Admin Pip; window; two figure rows (Ended with it done, Thumbs down, Actions failed, First word; Refused at the door or one per reason, Permission refusals, Answered by a backup model, Proposals accepted) with hints; partial line; By area table (7 columns, low rows tinted, the rule in words); By tool table (7 columns); Why people rated answers down; Answers to review (why, answer id, account, note); "No area or tool is low"; empty; loading; error; refused.
**Wrong**: eight equal figures; low rows barely tinted.
**Change**: summary "**82%** of 410 answers ended with the thing done."; switches top right; figures in one panel; low rows marked by an amber chip, not a tint. **Tests**: `pipQuality`. **Risk** low. **Size** S.

## 19. `/admin/ops/call-mistakes`: Call mistakes (`CallMistakesScreen.tsx`, `SpeechFixes.tsx`)
**Who**: `ops:manage`.
**Keep**: description; mistakes table, 10 columns (mistake with its rule, latest call as the client, 7 days, 30 days, accounts, since fix, last seen, state, fix note with when and who, Mark fixed) with sorting; Mark fixed dialog (what changed, required); Script fixes table (agent and client, mistake and how found, state and why it ended, fixes, versions, live since, opened); Speech-habit fixes table (6 columns); ⓘ per section; two limit lines; empties; loading; error; refused (hides the two lower sections).
**Wrong**: seen in the photo: ten columns squeeze the first until "receptionist" breaks mid-word, and "Mark fixed" wraps; the state is a dot in column eight.
**Change**: summary "**3 kinds** of mistake are not fixed, 1 came back after a fix." from `data.items` states. State chip to column 2 ("Back after the fix" red, "Not fixed yet" amber, "Fixed" green); fix note under the mistake's name instead of its own column (nothing lost); minimum widths. Agent squares in the lower tables.
**Tests**: `callMistakes`, `adminCloseOnSuccessToast`; check for column-order assertions. **Risk** medium. **Size** M.

## 20. `/admin/ops/call-words`: Call words (`ops/call-words/CallWordsScreen.tsx`)
**Who**: `ops:manage`.
**Keep**: description; amber notice "N lists need your words"; Show select (Needs your words (n) / Edited / All lists (n)); search; groups; row: name, note, preview (140 characters), "Needs your words", Edited / As shipped, Edit, what was asked for; editor: words with a shape hint and parse error, why, Save, Use the shipped words, Cancel, "Changed before" list; a row stays listed while its editor is open; unsaved guard; About these lists; four empty sentences; loading; error; refused.
**Wrong**: notice, select and rows all say "needs your words"; long word lists are the loudest thing.
**Change**: summary "**4 lists** need your words." and keep the notice's second sentence under it; one panel per group; amber needs, green Edited, grey As shipped; Show and search in one filter row. **Tests**: `opsCallWords`, `adminAuditW5`, `adminCloseOnSuccessToast`. **Risk** low. **Size** S.

## 21. `/admin/ops/call-lines`: Call lines (`ops/call-lines/CallLinesScreen.tsx`)
**Who**: `ops:manage`.
**Keep**: description; notice "N lines need your words" with counts by language; two kinds with descriptions; one sub-section per line (8 names, with its use); per language: name, the line with its own `lang`, the "until then" sentence, chip (Your words / As shipped / Needs your words / English is said / Draft), Write it / Edit; editor with the script rule, the machine-draft sentence, Save, Use the shipped line, Cancel; "Languages clients cannot choose yet (n)"; several editors open at once; unsaved guard; loading; error; refused.
**Wrong**: eight lines by many languages read as one endless list.
**Change**: summary "**6 lines** need your words: Telugu 4, Hindi 2." (`waitingByLanguage`). One panel per line, chip at the right edge in a fixed column. Keep the API's order. **Tests**: `opsCallLines`. **Risk** low. **Size** S.

## 22. `/admin/ops/spoken-style`: Spoken style (`ops/spoken-style/SpokenStyleScreen.tsx`)
**Who**: `ops:manage`.
**Keep**: description; language select with the review state per language; review notice (reviewed by a native speaker / awaiting, stamp, X of Y approved); Publish form (nothing changed / N changes sentence, Reviewed by, Note, Publish to live agents, receipt); one section per kind with Add where allowed; entry: business type or opening label, text, "in every agent's instructions", "said while a reply is slow", status chip, "Not published yet", Approve / Edit / Retire; four form shapes; Published before; loading; error; refused.
**Wrong**: Publish changes every live agent in that language, yet it sits mid-page like any form button.
**Change**: summary "Telugu: **48 of 60** entries approved, **3 changes** not published." Language select top right; side column: Publish panel with its live-agents sentence; main column: one panel per kind. Approved green, Needs review amber, Retired grey. **Tests**: `opsSpokenStyle`. **Risk** medium: publish reaches live calls. **Size** M.

## 23. `/admin/ops/voices`: Voices (`ops/voices/page.tsx`, `hosted/*`)
**Who**: `ops:manage`. States before the list: refused, loading, error, "No voices to manage here" with the API's note.
**Keep**
- Description; Refresh with ⓘ; **Add voices**; the re-read note; counts offered · added · on the platform.
- Filters: search, tier chips with counts, State, Preview, Accent, Gender (the last two only when there is a choice), active-filter chips, clear all, count.
- Row: play or no-preview, name (opens the drawer), meta, chips No preview / Archived / Gone from the platform / Real person's clone / what blocks a clone / Our clone, tier, used by, Offered switch (closed with a reason), inline error; Show more; empty and filtered empty.
- Studio voices: Ready / Not ready with ⓘ, live Studio agents, 4-step checklist with links into configuration; loading; error.
- Add drawer: multi-select with play, filters, find by id, why a voice cannot be added, partial result (failed ones stay ticked). Voice drawer, 8 sections: Preview (play, generate with its charge note, upload), Offer (add, switch, archive with why not, restore), Name clients see, How clients find it (tone, gender), Details, Agents on this voice, Cloned voice of a real person (consent record, signed document, replace, remove the mark).

**Wrong**: Refresh is wider than Add voices; the filters wrap unevenly; two headings for one Studio set-up.
**Change**: summary "Clients can choose **6 voices**. **2 added** voices have no preview." (`offered`, rows without a preview). Tier chips grey. Studio set-up panel above the list until Ready, then below it. Main action Add voices.
**Shared**: FilterToolbar, Checklist (campaigns uses it), Drawer, FileDrop. **Tests**: `opsHostedVoices`. **Risk** medium: consent records, the largest drawer. **Size** M. The set-up of an engine uses its own voice list (`SetupVoices`), but Studio readiness is read here: leave this page alone in the last days before the switch.

## 24. `/admin/ops/voice-comparison`: Voice comparison (`ops/voice-comparison/*`)
**Who**: `ops:manage`; hidden in the menu otherwise, refusal line on the page.
**Keep**: description; Set-up (Sarvam / Cartesia voices ready, steps); New round (language, name, up to 3 voices a side, at most 20 sentences of 200 characters, pair count and the limit of 120, what is missing, Start the round); Rounds (rated of pairs, finished, Open, none yet); a round: progress sentence with the providers hidden, "Pair N of M", the sentence with its `lang`, play A/B with load error, two 1 to 5 scores, the preference, Save and next, pair numbers (rated ones marked), Finish and show providers, Back to rounds; results: per provider, no preference, the voices table, cost note, Download CSV.
**Never** show a provider's colour or name before Finish: the test is blind.
**Wrong**: the only screen in this lane still built from `Card`, so it looks different; set-up (two yes/no lines) leads.
**Change**: summary "Both providers are ready. **2 rounds** so far, 1 finished."; panels as elsewhere; scores as five buttons, the chosen one green; A and B at equal weight. **Tests**: `opsVoiceComparison`. **Risk** low. **Size** S.

## 25. `/admin/ops/dnc`: Do-not-call list (`ops/dnc/*`)
**Who**: menu `ops:manage`; writes lock with a reason and the row action column disappears without it.
**Keep**: description; **Suppress numbers**; count or "Showing the 500 most recently added"; "Released …" note; search (filters what is loaded; when cut off, "Search every suppression" asks the server, three answers); table Number (copy) / Source / Added (sortable) / Release…; suppress drawer: warning block (every client, inbound unaffected, not the DND register with its glossary term), numbers with ⓘ, limit, source with help, reason, typed SUPPRESS, result counts (Suppressed / Already suppressed / Not a usable number) with the privacy sentence; release drawer: warning, reason on file, typed RELEASE; on error, the sentence that it will not guess; empties.
**Wrong**: plain table on cream; source reads as a long grey sentence.
**Change**: summary "**128 numbers** are never called for any client." (or "at least 500" when cut off); panel with search and table; source chip: told by a regulator amber, our own decision grey. Main action Suppress numbers. **Tests**: `opsGlobalDnc`, `glossary`, `shellNavigation`. **Risk** medium: a legal list. **Size** S.

## 26. `/admin/ops/maintenance`: Planned maintenance (`ops/maintenance/*`)
**Who**: `ops:manage`.
**Keep**: description; current window with ⓘ, state chip (5 states), "Activated on the deadline…" chip, what the state means, drain counts with the "floor, not a total" notice, Opens / Ends / Drain deadline, what was still running at activation, what clients are told, Change window, Call it off / End now and reopen the portals / Stop now (confirm, consequences), what ending restores; no window: empty with Schedule a window; schedule and change drawers (times, text 10 to 500, drain 1 to 240, notice-lead hint, already-told notice); Recent windows table (state, when, text, forced); disclosure "A window never hangs up a call or deletes anything"; loading; error "not an empty schedule".
**Wrong**: state and times are plain text; Change and End have nearly the same weight.
**Change**: summary = the sentence for the current state, or "No window is open."; left panel the window with its chip (Scheduled grey, Draining amber, Active red, Finished green), right panel the facts; history panel below. Main action Schedule a window, only when none is open. **Tests**: `maintenance`, `formatterGuard`. **Risk** medium: it closes the client portals. **Size** S.

## 27. `/admin/ops/whatsapp`: Clients' WhatsApp (`ops/whatsapp/WhatsAppAdminScreen.tsx`)
**Who**: `admin:tenants`.
**Keep**: description; New clients this week (bar, N of the limit, limit sentence); WHYB Voice's Meta set-up (4 checklist rows with ⓘ); Webhooks (last-heard chip with the 24-hour quiet rule, callback URL); Clients (client · verified name, phone, quality, limit, templates approved / waiting / refused, set-up / Meta / last failed send errors, status chip); empty; loading; error; refused.
**Wrong**: one grey line carries six facts per number; the clients come last; the callback has no copy button.
**Change**: summary "**4 numbers** connected. 2 of 10 new clients used this week."; clients panel first with those facts as columns; side: limit, set-up, webhooks (add a copy button). **Shared**: ChecklistRows (campaigns uses it). **Tests**: `whatsappConnect`. **Risk** low. **Size** S.

## 28. `/admin/ops/kit`: Interface kit (`ops/kit/*`)
Not in the menu. **Keep**: title, 8 anchor links, every demo in 8 sections. **Convert FIRST**: the new look is proved here without touching real work. Offer both looks (a switch that sets `data-look`), so the old values campaigns keep can be compared side by side. **Tests**: `charts.test.tsx`, a11y. **Risk** low. **Size** S.

---

# CONVERT LAST, AFTER THE ENGINE SWITCH (the founder uses these before 31 Dec 2026)
Nothing here may change layout, label or position until the switch is done and has held. Because `data-look` is per route,
shared pieces can still change for other routes meanwhile.
**Freeze the pages the flow passes through too**: `/admin/ops` (big red switch, Pipecat Cloud, engine health) and the tenant pages it opens
(`/kyc`, `/numbers`, `/agents/<id>/prompt`; another lane).

## 29. `/admin/new-numbers`: New numbers (`new-numbers/NewNumbersScreen.tsx`, `PapersDrawer.tsx`)  [LAST]
**Who**: `admin:tenants`. Opened from the menu, from Switch engine, and with `?client=<tenant>` (opens that client's documents).
**Keep**
- Description; refusal reason; no account yet: empty with Set up an engine; Bolna / Our own call loop switch, only when both have accounts.
- "N clients not told what to do yet." with Write to all N / the first 100; the confirm lists every name (only from 2 clients up).
- Row: client link (its numbers), turn chip (Our turn amber / Client's turn grey / Being checked grey / Done green), place sentence (13 steps, "It sent the certificate…", suspended sentence), "Told <day>", "Now <old>. New <new>", "not in its own name yet", "3 old numbers, 1 new", "Planned for X" with Plan it here instead.
- One next step per state: Review, Send its documents / File its documents / Put it right, Check now, Get its number, Switch engine, Give up the old number (irreversible dialog), Write to the client / Write again, and Documents; "The first N are listed."; empty; loading; two errors.
- Drawer: standing (8 states, reason, sent and read times, reference with copy); "not verified yet" with link; its own account at the carrier; what the carrier gets (business, GST number, owner, each copyable); certificates to open (blocked pop-up message); "also asks for"; Send to X with its rules; "The documents leave WHYB Voice…"; ask the client for a certificate; record the result (result, id there, what they said); unsaved guard; loading; error.

**Wrong**: no overall progress; "Our turn" is too quiet; buttons of three ranks on one row.
**Change (later)**: summary "**3 of 12 clients** are on their new number. **2** wait for us." from `clients[].turn` (say "of the first N" when the list is cut). One panel; amber "Our turn"; the one next step filled green on our-turn rows, bordered elsewhere. The API's order. Main action Write to all.
**Tests**: `newNumbers`, `engineSwitch`, `liveTopics`. **Risk** high: files legal papers, gives up numbers for good. **Size** M.

## 30. `/admin/ops/engine`: Switch engine (`EngineSwitchScreen.tsx`, `SwitchDrawer.tsx`, `SwitchProgress.tsx`)  [LAST]
**Who**: `platform:config`.
**Keep**
- Description; engine in use: name, In use / Not answering, agents line (with those left behind), Open its settings; "is not answering since …" notice with Switch to <the ready one>.
- The run: from → to, chip, progress bar or "No agents to move.", ended time or reassurance, Pause / Resume, Go back to X (closed with a reason), not-moved list (agent link, client, reason, time, Try again each, Try all again), errors.
- "N clients not on a new number", its sentence, Open New numbers.
- Other engines: name, Ready or x of y done, next missing step, agents line, Open / Set up, Switch to this.
- Switch drawer: agents to move, calls running, clients whose numbers cannot be used, free-trial number warning with link, agents that cannot move with reasons, voices that will change, accent warning with Choose voices, Show every agent (over 20), Why (audit log), Switch to X, Cancel, errors.
- Loading; error.

**Wrong**: the live engine has no more weight than the others; its state is a dot.
**Change (later)**: summary "**Our own call loop** answers every call. **12 agents** are on it."; left panel the engine in use (chip green, red when not answering) with the run panel under it, right panel the others. Run chip: moving blue, paused amber, finished green. Switch buttons stay bordered, never the page's green main action.
**Tests**: `engineSwitch`, `engineSetup`, `adminLlmModel`. **Risk** high. **Size** M.

## 31. `/admin/ops/engine/[engine]`: one engine's set-up (`EngineSetupScreen.tsx`, `SetupStep`, `SetupVoices`, `TryOneAgent`, `EngineGone`)  [LAST]
**Who**: `platform:config`; key rows need `platform:secrets` (reason shown otherwise). `?step=<code>` opens, scrolls to and focuses that step.
**Keep**: back link; name; In use / Ready / x of y done; three descriptions; Switch to X, only when ready; one disclosure per check (Done / To do, what is missing, first undone opens, "Next: …"); step bodies: setting rows (the same `ConfigRow` as configuration), key rows (the same `SecretRow`), per-minute price, data use, voices per language (counts in the options, switch, sample, Get its voices / Read the list again), model price, answer addresses (two to copy, "They hold a secret"), Plivo balance (Enough / Low / Nearly gone / Not read, time, failures, alarm levels), "kept in the server's own settings file"; Does it answer? → Check now with results; Try it with one agent (list, Move back, Show all, choose an agent, what changes, why blocked); Still recorded here → This engine is gone (irreversible, two-stage); a failed refresh shows the error above the steps it still has; unknown engine name; loading.
**Wrong**: long steps hide how far along you are; keys, settings and prices look alike.
**Change (later)**: left: steps panel with green ticks and progress; right: Does it answer?, Try it with one agent. Summary "**7 of 9 steps** are done. Next: Plivo keys."
**Tests**: `engineSetup` (427 lines). **Risk** high. **Size** M.

## 32. `/admin/ops/config`: Platform configuration (`ops/config/*` and panels in `ops/`)  [LAST]
**Who**: hidden unless `platform:config`; credentials need `platform:secrets`. Deep links `?section=` with `panel=`, `credential=` or `setting=` (opens folds, scrolls, highlights), used by the engine, voices, healer and reply-times screens. Keep every id and anchor.
**Keep: frame** description and ⓘ; store warnings (never read / last refresh failed); version and last change; live-apply line (moving, stalled, failures per agent); search (`/` focuses) over settings, panels, credentials and model names, "Edited from default" chip, result groups with Open section, "Not searched…", suggestion, Clear search; section menu from the API (Voice engine, Telephony, Calling limits and pacing, Language models and tiers, Speech, Knowledge search, Billing and pricing, Compliance, Integrations, Notifications, Auto-healer, Security and access, Infrastructure, Observability, Other) plus Credentials and keys; a hint per section; subsections; "Not used by the current engine"; empty section; unknown-panel notice; withheld panels; forbidden and unreadable states; unsaved guard when changing section.
**Keep: a row** label, value, description, state line (default / edited / locked, engine only), note, locked reason, no-version-tag sentence, Change, Reset to default / Clear (dialog), Switch engine link on `engine`, Details (details, key and env var with copy, stored form, default, reason, timing, needs care), receipt with "has not picked up the change yet".
**Keep: the change drawer** current value; an input per kind (on/off, segmented, cards, select, several, text, number, money, percent, phone, email, url, date, trial number, client, default voice with samples); range and duration in words; server errors; model-unavailable notice; what changes and when it applies; risk notice; reason presets or your own; typed confirmation for high risk; Use the default; why Save is closed; "someone changed this first" with three choices; the refused rate card's list.
**Keep: panels**
- `RateCardPanel`: card table (8 columns), volume, plan, exchange, speaking-rate and floor explanations, plan ladder, three verdict blocks, scheduled cards with Withdraw, Record a new card (grid with change notes, date, reason, how many clients are emailed, typed RECORD, refusals).
- `EngineMinutePricePanel` (also in [engine]): per engine, sold as, published parts with sources, Plivo's list price, record form, fees and number rent.
- `FxRatePanel`; `NumberPricePanel`; `TtsPlanFeePanel` (month, per vendor); `ModelPricingPanel`: dollar models with verdicts and who needs them, rupee models, voice prices, indexing prices, four forms. `ModelPriceForCalls` is used in [engine].
- `InCallDataUsePanel` (also in [engine]), `DashboardDataUsePanel`: attestations, shared form. `EnvOnlyKeys`.
- `SecretsPanel` (rows also in [engine]): Set / Not set / Set on the server, last four, versions, who, Install / Rotate / Remove, Test with the vendor, Make one, typed confirmations, receipts. `KeyManagementPanel`: counts, do-not-remove warnings, typed REWRAP.

**Wrong**: one 900px column beside a grey menu; attestation panels are walls of label and value; verdicts in three styles (badge icons, dots, bars).
**Change (later)**: summary "Version **214**, last changed <time>." with the live-apply line under it (both read today). White section panel at the left, selected row soft green; search top right; each subsection and each panel its own white panel; one chip style for verdicts. No text is cut.
**Tests**: `ops.test.tsx`, `opsConfigControl`, `opsConfigDetails`, `opsConfigPickers`, `opsConfigSections`, `opsHardening`, `opsRateCard`, `opsLiveApply`, `opsEngineMinutePrice`, `opsDefaultAgent`, `adminRateCardBreakeven`, `fxRate`, `numberPricing`, `ttsPlanFee`, `phoneService`, `adminIdentity`, `shellNavigation`. **Risk** high: live settings, money and keys. **Size** L, the largest in admin. Split it: frame and rows, then billing panels, then model panels, then credentials.

---

# Order I would convert in, and why
0. The admin header by route and `data-look` on the document (portals), then `ops/kit` as the proof.
1. Read-only, no writes: `health`, `holds`, `kyc-reviews`, `ops/reply-speed`, `ops/pip-quality`.
2. Lists with small writes: `call-complaints`, `calling-numbers`, `announcements`, `ops/alerts`, `ops/whatsapp`, `ops/voice-comparison`.
3. Word and report screens: `ops/call-words`, `ops/call-lines`, `ops/call-mistakes`, `ops/reply-times`.
4. Work queues and money: `qa-sampling` and its detail, `spend`, `payments`.
5. People and platform effects: `operators`, `ops/dnc`, `ops/spoken-style`, `ops/healer`, `ops/maintenance`, `assistant` (with the client Pip page).
6. **Stop for the engine switch.** `ops/voices` goes either a clear week before it or right after it.
7. After the switch has held: `ops`, `new-numbers`, `ops/engine`, `ops/engine/[engine]`, and `ops/config` last of all.

Until then those five routes keep the old shell as well, so the founder sees one unchanged console while he goes live.

# Missing from the shared kit
1. Route-level `data-look` on the document, reaching portals, with the matching admin header (title, summary, actions).
2. A white panel (Section's heading on a 12px bordered ground, never nested) and a page grid (wide + side).
3. A soft filled chip look for `StatusPill` under the scope.
4. The agent square with its initial and colour. Admin mixes many clients' agents, so it must work from one agent id (Script fixes rows carry `agent_id`).
5. A row list with real shared columns (holds, health and voices each hand-write a grid, which is how B2 happened).
6. One locked-reason line (Lock + reason), one verdict mark (BadgeCheck / TriangleAlert + words) and one inline warning block; each is written out again in many ops panels.
7. One label/value fact list; `dl` markup is repeated across the ops panels, `SettingRows` covers most cases.

# Decided here
- Super admin chip amber, not green. Clear/Studio tier chips grey. Switch engine never gets the green main button. The two ops switches stay open and visible.
- No summary sentence above needs a new API read.
- **Questions for the founder: none.**

# Bugs seen (not fixed)
- **B1** `health/page.tsx:237`, `holds/HoldsScreen.tsx:206`: `NOTICE_BAR` sets the border colour on all sides, so the hairline between rows also takes the status colour (visible in the health photo).
- **B2** `holds/HoldsScreen.tsx:164`: the heads and each row are separate grids with an `auto` last column, so "Waiting" and "Held on" sit about 33px right of their values.
- **B3** `spend/FleetSpendScreen.tsx:371` sends the reader to "Ops → Pricing → Per-minute rates", which does not exist: the panel is in Platform configuration, Voice engine. `VoiceCostModel.tsx:130,277` ("the ops model-prices panel") and `WhatsAppAdminScreen.tsx:39` ("Ops > Config > …") also name places in words where `configHref()` could link.
- **B4** `ops/CarrierRecordingsPanel.tsx` (Delete this recording, for good) and `ops/PipecatCloudPanel.tsx` (Stop this session, ends a live call) act on one press with only a sentence above; comparable admin actions ask first.
- **B5** `payments/PaymentsScreen.tsx`: a half-written contest (summary, files) has no unsaved guard; recent payments print `client <id>` instead of a name.
- **B6** `call-complaints/CallComplaintsScreen.tsx:63`: "now" is fixed when the page opens, so a due chip does not turn red if the page stays open past the deadline.
- **B7** `ops/opsLanguage.tsx` `TM_STATUS` help text says campaigns need an active registration; the panel itself says no gate asks for it.
- **B8** `ops/call-mistakes`: at 1440px the first column breaks words mid-letter (photo).
- **B9** `payments` (`WEBHOOK_HOST`) and `ops/whatsapp` write `https://api.whybvoice.com` into the component, so any other environment shows the wrong address.
