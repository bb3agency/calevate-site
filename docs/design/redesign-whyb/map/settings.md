# Map: lane `settings` (14 Dec 2026, read only)

Paths are under `apps/web/src/app/c/[slug]/` unless they start with `components/` or `lib/`. Line numbers are at e9419a8b7.

**Evidence.** Keep lists come from the source. No client photo of my screens existed in `ui/before/` while I worked (only `home.png` and
admin), so "wrong today" points come from the source and from the one older shot `ui/billing.png`. That shot's made-up data puts billing in
the "not prepaid" state, so a before/after comparison of photos or control lists will NOT prove the balance, add credit, fee, unfinished
payment, auto top-up or trial states. Those need component tests or fixtures.

---

## 0. Rules for every screen in this lane

### 0.1 What every screen keeps
- **The page name comes from the top bar today** (`ClientTopHeader.tsx:81`, the only `h1`, text from `lib/clientNav.ts`). None of my screens
  passes `title` to `PageHeader`. The new look puts a big title in the page, so the bar's `h1` must go on converted routes only. Exactly one
  `h1` at all times. At 1440px the bar cuts "Credits & billing" to "Credits..." (`ui/billing.png`), so the move is a real gain.
- **View-as**: every link goes through `href()` from `useClientRealm`; keep it. An operator viewing as a client is refused some writes by name
  (`useActAccess`, `session.impersonateOrg`): spending limit (`billing/UsageTab.tsx:394`), confirming calling numbers
  (`verify-business/CallingNumbers.tsx:51`), the pledge, KYC upload, team changes, erasure, opt-out restore, connecting accounts.
- **Roles**: `org:manage`, `billing:read`, `leads:dispatch`, `calls:read_raw` are owner only. Staff hold `wallet:read` and see the screens with
  `RestrictionNote` or disabled controls carrying the reason in `title` / `waitingFor`. Keep every reason visible where it is visible now.
- **Trial**: before the first test minute the sidebar shows only six entries, and of my screens only billing is one (`lib/clientNav.ts:230`).
  The others stay reachable by link and by Find. Verify business is shut during the trial unless self verification is open.
- **Pip**: each screen declares its facts and fields (`useCopilotSurface`). Field ids must survive: `team-invite-email`, `team-invite-role`,
  `billing-tab`, `billing-month`, `consent-lookup-phone`, `consent-phone`, `consent-answer`, `consent-status`, `consent-source`,
  `consent-call-id`, `dnc-paste`, `dnc-source`, `calling-numbers-list`.
- **Feedback**: every button has idle, pending, done and error words (`ActionButton`); every read has skeleton, `ProblemNotice` with retry,
  empty and filled. Keep the words.
- **Unsaved changes guard** on: business profile (both modes), model choice, call outcomes, campaign/line notes.
- **Section help**: `Section` shows its description under the title on wide screens and inside the info tip on phones (`console/section.tsx:56-68`). Keep both.
- **60-character rule**: `clientSettingsCopyLength`, `simpleCopyLegal`, `simpleCopy`, `billingShortCopy`, `sharedPiecesShortCopy` refuse a
  default line over 60 characters (`tests/shortCopy.ts:22`). The summary sentences below are written to fit as two short lines; check with large numbers.

### 0.2 Wording that must stay word for word, in view, never behind a new tap
Move the box, never the words.
- **Agreements**: `readiness.verdict`, `acceptance_statement`, `provisional_notice`, document titles and headlines, blocker title/reason/next step
  (all from the server); `agreements/copy.ts` whole.
- **Verify business**: `pledge.pledge_text` (blockquote) and "I have read the pledge and the disclosure, and accept them on behalf of the
  business." (`Steps.tsx:811,832`); `data.attestation_text` (`CallingNumbers.tsx:280`); blocker reasons; `digilocker_required_reason`;
  "What we said:" + `rejection_reason`; all of `About.tsx` and `DltRegistration.tsx`.
- **Call notices**: `truthful_answer_rule` (lead in view, rest inside "How these work") and the paragraphs at `CallNoticesScreen.tsx:129-149`.
- **Alerts**: `current_notice_text` in the blockquote, "I agree, send me WhatsApp alerts" (`consentControls.tsx:35-40`).
- **Privacy notice**: `disclaimer`, both `CALLER_NOTICE_KEPT` lines, the notice document, the short notice and its own disclaimer.
- **Do not call**: `DNC_KEPT`. **Data rights**: `DATA_RIGHTS_KEPT`, the limitations list, the certificate, `REMEMBER_COPY.confirmBody`.
- **Messaging consent**: `CONSENT_COPY` verdicts, "Not on this list: an opt-in has to come from the customer.", `STATUS_COPY`, the rules in `HowItWorks.tsx`.
- **Breach**: `BREACH_COPY.notAdvice`, the steps with their times, `RECORD_SHEET`, `CUSTOMER_MESSAGE`.
- **Money**: `GST_STATUS_SENTENCE`, "Do not pay again", the run-out sentences (`HERO_COPY`), expiry sentences, the `WhatCallsCost` facts.

### 0.3 Colours for this lane
The mock's soft chip, always with its word:
- **green**: done, on, accepted, verified, paid, arrived, within limit;
- **amber**: your move, next step, due soon, expires soon, credit low, trying again;
- **red**: stopped, refused, overdue, did not arrive, proof not accepted, credit ran out;
- **blue**: moving on someone else's side (proof sent, in review, Meta reviewing);
- **grey**: off, not needed, locked, revoked, test.

No large coloured panel: a problem is a white panel with a red or amber chip and its button. Only the one main action is deep green. Agent
colours appear where an agent is named: billing by agent, the outcome agent filter, what your agents remember, line problems, privacy notice
groups, API key agent ticks.

### 0.4 Campaign pieces that live INSIDE my screens (must not change for campaigns)
| Where in my lane | Campaign piece | What to do |
|---|---|---|
| Lead details, "Campaigns" and "Inbound lines" | `campaigns/FoldSection` (`FoldGroup`), `campaigns/CampaignNotes` (`JobNotes`, `NotesEditor`), `campaigns/campaignStatus` | leave folds and their colours as they are; only the panel around them is new |
| Alerts, "Alerts on answers" | `campaigns/JobAlerts` (`JobAlertsBody`), `agents/panels/teamAlerts` (`Group`, `Tick`) | same file, no edit |
| Lead details rows | `components/leadFields/LeadSuggestions`, `agents/panels/extractionRow` | used on campaigns too: no edit |

Because the new look is a token scope, these pieces WILL take new token values on my routes. The founder's rule covers campaign pages, so that
is allowed, but `FoldSection`'s tints (`text-info`, `text-warn`, `series-*`) must be checked by eye there: his standing rule is that the folds
keep coloured tabs on tinted cards.

Shared kit also used by campaigns, changeable only behind the scope: `ui`, `arc/feedback`, `console/section`, `console/pageHeader`,
`console/statusPill`, `console/infoTip`, `confirmDialog`, `why`, `interior/segmented-control`, `interior/progress-bar`, `interior/task-steps`,
`interior/copy-button`, `console/emptyState`, `console/emptySketch`, `console/choiceCards`, `console/metric`, `console/valueFlash`,
`console/checklist`, `formValidation`, `fileDrop`, `arc/menu`, `arc/number-field`, `arc/field`, `arc/ist-dates`, `copilot/AskAssistant`.

Not imported by campaigns directly: `console/settingRow`, `console/dataTable`, `console/drawer`, `console/iconTile`, `console/serviceLogo`,
`console/chooser`, `console/savedTick`, `arc/bar-chart`, `arc/donut-chart`, `arc/tier-comparison`, `arc/usage-meter`, `arc/stats-band`,
`arc/money-input`, `arc/period-toggle`, `arc/accordion`, `arc/popover`, `arc/radio-group`, `modelTierSetting`, `businessProfile/*`,
`noticeDocument`, `invoiceDocument`, `receiptDocument`, `typedConfirmation`, `sheetChooser`, `passwordInput`.

Overlays (drawers, dialogs, menus, popovers) must carry the scope too. If they are portalled outside the scoped element they open in the old cream look.

### 0.5 Page widths today
Alerts, team, line protection, models, call notices, agreements: 2xl. Business, lead details, verify, breach: 3xl. Billing, integrations, API
keys, consent, do not call, data rights: 4xl. Privacy notice: full, with a 17rem side column. The half-empty right side at 1440px is the main
visual fault of this lane. New shape: main column `1fr` + side column 372px (the mock's grid), one column under 1024px, in today's reading order.

---

## 1. Alerts: `/settings/alerts`
**Files**: `settings/alerts/AlertsScreen.tsx`, `AlertTable`, `TeamList`, `consentControls`, `DailySummary`, `DesktopAlerts`, `PhoneAlerts`, `JobAlertsList`.
**Who**: the owner changes; staff read, but their own bell/computer/phone ticks are theirs. **Reached**: sidebar Account > Alerts; links from notes and alerts.

**Keep**
1. Header sentence "Who hears about hot leads, where each alert reaches you, and your daily summary." in the account's own word for hot leads (`AlertsScreen:136`); `RestrictionNote` (`:138`).
2. **Who hears** (`:140-237`): "Each person once per ..., within two minutes."; info about name, link and full number.
   - "You": "Email to your account email · Always on".
   - WhatsApp states: no mobile number ("Off · needs your mobile number" + "Add your mobile number"); read failed + retry; loading; Off; On; "On since <date>"; "WhatsApp is not ready yet" notice; record error.
   - Grant: notice text + "I agree, send me WhatsApp alerts" + lock reason. Withdraw: "Stop sending me WhatsApp alerts", "Email alerts continue. Turn back on any time." + lock reason.
   - Team (`TeamList`): loading; failed + retry; each contact's address, channel and state (Waiting for the code / Its WhatsApp was disconnected / Gets the alerts you chose); Remove; unverified: code field, Confirm, Send a new code; row error.
   - Add: "Add someone from your team" or "The list is full. Remove someone to add another."; form: Send by email/WhatsApp (only with a connected account, else "WhatsApp needs your own account." + Connect WhatsApp), address with two labels and hints, WhatsApp account, approved template, template language, blanks order (2 choices), error, "Add and send code", Cancel.
   - "Each agent sets what counts." + Open agents.
3. **What you hear about** (`AlertTable`): info; grid of kinds x Bell/Computer/Phone/Email/WhatsApp with three cell states (tick, "Always" + why tip, "–" with screen-reader words); hot-lead row renamed to the account's word; "Email, WhatsApp and the limits below are set by the owner."; Quiet hours switch + hint + From/Until; "Most alert emails in a day" (7 choices); Save alerts; error; "Try it:" sample email, sample WhatsApp (only if `governs_account`) with their two toasts. ARIA table roles, and on phones each cell names its channel.
4. **Alerts on answers** (`JobAlertsList`): info; loading; failed + retry both; "No campaigns or lines yet."; a fold per inbound line then per unarchived campaign with its kind; the body loads only when opened (`:71`).
5. **Daily summary**: restriction; switch; hint built from email/WhatsApp and the slot; Evening 9 pm / Morning 8 am only when on; error; loading.
6. **On this computer**: On / Off / Not available; three hints (blocked, unsupported, kinds); turn on / off.
7. **On your phone**: not switched on yet, iPhone install steps, unsupported, blocked, Off + Turn on; this device with name, On / Paused until, Pause 1 hour, Pause for today, Resume, Send a test, Turn off; other devices with added date and Remove.

**Wrong today**: seven equal sections in one narrow column; who hears and the grid weigh the same as device settings; the add-a-person action is at the bottom of a list; state is grey text; right half empty.

**Change**
```
Alerts                                                     [Add someone from your team]
3 people hear about hot leads. Daily summary is on.
+ What you hear about (grid, quiet hours, cap, save) --+ + Who hears: you, WhatsApp, team -+
+ Alerts on answers (folds, untouched body) ----------+ + Daily summary -------------------+
                                                        + This computer / Your phone ------+
```
Summary: 1 + verified contacts (`useTeamContacts`) and `useDailySummary().enabled`; say only the half that has loaded. The header button opens
the same add form inside the panel and focuses it; when the list is full the existing sentence shows instead. Chips: green On, amber Waiting for
the code and Paused, red "Its WhatsApp was disconnected", grey Off. The grid needs the wide column.

**Shared with campaigns**: 0.4. **Tests**: alertTable, teamAlerts, whatsappAlerts, desktopAlerts, clientSettingsCopyLength, a11y. **Risk medium** (many conditional rows), **size M**.

## 2. Business profile: `/settings/business` (and `?mode=steps&step=<id>`)
**Files**: `BusinessProfileScreen`, `ProfileSection`, `BusinessCopySection`, `SetupWizard`, `SetupDone`, `SetupChecklist`, `components/businessProfile/{SectionEditor,HoursEditor,fields}`.
**Who**: owner edits, staff read. **Reached**: sidebar; `/setup` redirects to the one-at-a-time mode with its `step`; first-agent flow; dashboard checklist.

**Keep**
1. Switch All answers / One at a time, kept in the address; "Leave without saving?" when any section is unsaved (Discard changes / Keep editing).
2. **All answers**: loading; failed + retry; restriction; `SetupChecklist` (hidden when complete with no blockers; shows blocker messages and nudges); "Your business": business name, legal name "From your verification." or the Verify your business link (its class is read by `phoneSweepW9.test.tsx:144`); one form per section:
   - hours: 7 days, opens, closes, Closed, "Not set", "Copy Monday to Tuesday–Friday", per-day errors;
   - branches: name, address. What you offer: name, price only when the business quotes one, note; the label is the business's own word;
   - questions: question, answer. Staff: name, said as, role. Booking rules: 2000 characters;
   - languages: offered plus already held. Contacts: name, mobile, when to call. Facts: fixed ones with hints, own ones name + what to say.
   - Each: add, remove row, empty line, example placeholders, server field errors, local problem, error, Save (off until changed), "Your agents use this now.", section help in the tip.
3. **Your examples** (below the forms, `:155`): last refreshed (6 wordings), hint, "Refresh now" through Pip, "Add what your business offers below to get examples." / "Still learning what your business does" + Retry, stop message.
4. **One at a time**: "n of m done" bar; step list with done / skipped / to do marks, "Needed" tag, current step; "step x of y" / all seen; heading gets focus on step change; sliding change that respects reduced motion; first sentence with the rest behind Why; editor; problem; two errors; Back (not on the first), Skip (read-only users just move on), Save and continue / Save and finish; step kept in the address; a failed refresh keeps the page with a notice on top.
5. **Done screen**: ready or almost title, still-needed list, "Your answers" checklist with Open / Answer now / Skipped, Meet your agent (only with no agents), Go to dashboard, See all answers.

**Wrong today**: about ten look-alike forms down one column; what is missing does not stand out; no way to jump; help behind a tip on every section; the switch floats with no title.

**Change**: title "Business profile"; summary "7 of 9 answers given. Your agents answer with these." from `profile.setup.steps`; a blocker's own message when there is one. Right of the title: the mode switch, always visible; no main button, because each section saves itself. Main: one white panel per section with a chip (green Done, amber Needed, grey Skipped) from `stepStates`. Side, sticky: a jump list of sections with the same chips (the wizard's own step list, so one component), then Your business, then Your examples. Wizard: step list in the side panel, question in one white panel. If the examples move to the side, "offers below" becomes wrong there: reword or keep them under the forms. Decided: keep them under the forms.

No new reads. **Shared**: the editor is also used by admin account pages and "What your agents know": scope only. **Tests**: businessProfile, sectionEditorExamples, auditY6, phoneSweepW9, formValidation, businessCopy, simpleCopy, knowledgeProfile, firstAgent. **Risk medium-high** (drafts, unsaved guard, focus), **size L**.

## 3. Lead details: `/settings/lead-details`
**Files**: `LeadDetailsScreen`, `components/leadFields/{LeadDetailsView,CallOutcomesView,StageNamesView,ApplyToJobs,LeadSuggestions}`. The view is also admin's `/admin/tenants/[tenantId]/lead-details`.
**Who**: owner edits, staff read. **Reached**: sidebar ("Lead details" or the account's word); billing "Choose your goal".

**Keep**
1. "Every call becomes a lead. These are its columns."; restriction.
2. **Always captured**: fixed details with lock icons and their meaning; Rename opens one field each (40 characters), "Leave one empty to use the usual name.", Save names, Cancel, error.
3. **New ones start with**: origin sentence (4 versions, some with Why); drafting state "About a minute"; draft offer (first time / failed last time) with How it works and the Pip button; draft review: count, ticks with each reason, "Add them to" campaigns and lines with Tick all, "has its own list" and status, "Keep all n" / "Keep n of m", Keep none; starting list; "Use on campaigns and lines" panel, "Replace on n", confirm dialog, result sentence.
4. **Campaigns** and **Inbound lines**: hint; empty + New campaign / New line; a coloured fold per job with status, "In <agent>'s voice.", Open campaign / Open line; inside: suggestions (accept, not now, accept all, check now/again, why, evidence, save again), field rows, add a detail, import menu, save, conflict reload, take-effect line, Set alerts link. Fold ids `campaign-notes-<id>` / `line-notes-<id>`.
5. **How calls end**: info; agent filter when more than one; origin line (6 versions); Write them for me + waiting reason; outcome cards: dot, number, move up/down, delete, name (40), stage, meaning (200), counts when, not when (120); Add an outcome / At most n; autosave with its status sentences; conflict "Load the latest" + "What you typed is kept."; errors; no-agents state.
6. **Stage names**: info; six stages with dot and meaning; Rename stages with suggestion chips, Save names, Cancel, "Leave one empty to use the usual name.".

**Wrong today**: starts with a line of grey text, no summary; six sections of equal weight; outcome cards are heavy while the agent they belong to is a small chip; the last two sections are easy to miss.

**Change**: title from the nav word; summary "Every call fills 6 details. 4 campaigns and lines add more." from `core_fields.length` and `jobs.length`. Main: New ones start with, Campaigns, Inbound lines, How calls end. Side: Always captured, Stage names. Agent filter chips carry the agent's square. No header action.

**Shared with campaigns: strongest in my lane** (0.4). **Tests**: leadDetails, campaignNotes, agentScreensPhone, businessTypeMoved, phoneSweepW9, sharedPiecesShortCopy. **Risk high** (campaign code inside, shared with admin, autosave conflict), **size L**. Convert last, and only the frame.

## 4. Team: `/settings/team`
**Files**: `TeamScreen`, `InviteForm`, `teamRows`, `roles.ts`. **Who**: owner manages; staff read without emails; view-as refused by name.

**Keep**: restriction; errors for role change, remove, cancel invite, resend, members, invitations; **Invite someone**: email, role, role sentence + full rights in the tip, Send invite, error, issued notice ("Invitation sent to ...", works once until, check spam, tip); **Access removed** notice: leads still assigned, Give their leads to me, Choose who gets them, result count, error; count line "n people · n unused links"; table: Name ("(you)", unnamed, email under the name on phones), Email (owner only, from md), Role (staged select, Save role, its two consequence sentences, "Only another owner can change yours.", "Only an account owner can change this."), tip on Role, Actions (Send again, Cancel / Cancelling… / Try again as buttons, or a row menu on phones; Remove from account in the menu); invited rows with "Invited" + expiry; "Emails did not load. Try again"; "No unused invites." + 72-hour tip; loading; nobody state; remove dialog with both paragraphs.

**Wrong today**: a 2xl column squeezes a 4-column table; the invite form sits above the people; the count is the smallest text; pending invites barely stand out.

**Change**: title "Team"; summary "4 people can sign in. 1 invite is not used yet." (`members`, `invitations`). Main: people in one panel with round initials (people round, agents speech corners, so they never mix). Side: Invite someone. Access removed stays on top of the table. Chips: amber Invited; a role is not a state, so plain text.

No new reads. **Tests**: members, inviteLinkRoute, a11y. **Risk low-medium**, **size M**.

## 5. Line protection: `/settings/line-protection`
**File**: `LineProtectionScreen.tsx`. **Who**: owner changes, staff read.

**Keep**: restriction; **Backup phone**: error + retry with NO form on failure (`:82`), one of three forwarding sentences, mobile field, hint, format error, Save backup phone, Remove, separate button states; **Problems with your lines**: loading, error, "No problems in the last 30 days.", each: headline, Ongoing / Fixed, since or from-to, Your part, "What happened" fold (What happened, What we did), Ring back · n with call links, Turn line back on + confirm naming the agent; **Suggested fixes** (hidden with none): title · agent, body, action button or link to the right screen, Dismiss, confirm with the body, error.

**Wrong today**: the form comes first even when a line is down; a problem and a fixed one look alike; right side empty.

**Change**: summary "No line has a problem now." / "1 line has a problem now." from incident `state`, plus "No backup phone yet." when empty. Main: Problems (red Ongoing, green Fixed, agent name; the read carries `agent_name`, check it carries the agent id before drawing a square), Suggested fixes. Side: Backup phone. No header action.

**Tests**: lineProtection, a11y. **Risk low**, **size S**.

## 6. Call notices: `/settings/call-notices`
**File**: `CallNoticesScreen.tsx`. **Who**: owner changes.

**Keep**: restriction; loading; error; truthful-answer lead in view; "Saving…", "Saved. The next call uses this."; the blocked-by-an-opening case with `IntroducedOpeningFix`, retry and Open <agent>; two switches with their on/off sentences; the warning only when the recording notice is off while calls are recorded; "How these work" with every paragraph and the DPDP term. **Never change behaviour or words here** (founder's standing rule).

**Wrong today**: a mostly empty page; state readable only from the switch.

**Change**: summary "Both notices are on." / "AI notice on, recording notice off." from the two booleans. One white panel: two switch rows, the truthful rule line, the fold. Nothing else.

**Tests**: callNotices. **Risk low to build, high if words move**, **size S**.

## 7. AI model: `/settings/models`
**Files**: `ModelsScreen`, `OrganizationDefault`, `components/modelTierSetting`, `components/llmModelPicker`.

**Keep**: sentence + tip; error; loading; "Model your agents use" with source and saved tick; "... is not on yet" notice + Contact us mail; choices with detail, price ("No extra charge" / "+₹x / min"), difference from the model running now, unavailable reason, the in-use-through-the-default note; restriction; save bar only after a change, with Cancel and "Applies from the next call."; unsaved guard; "How the model is billed" (3 points, two links; hidden when there is no choice); the **included** version when there is no choice (`modelTierSetting.tsx:212`).

**Wrong today**: the model in use is small; the price, which is the point, is grey.

**Change**: summary "Your agents use <tier>, no extra charge." from `effective_tier_label` + `in_force_surcharge_inr_per_minute`. Choices in one panel, the one in use with a green "In use" chip beside the existing "the model running now" words; "How the model is billed" in the side column.

**Shared** with the agent page through `ModelTierSetting` (scope only). **Tests**: clientLlmModel, modelTierOneState. **Risk low**, **size S**.

## 8. Redirect routes (no design; must keep working)
- `settings/call-handling` -> `/agents` with the call-handling settings open (that panel belongs to the agents lane; `components/callHandlingDefaults.tsx`). Test callHandlingRedirect.
- `settings/phone-numbers` -> `/phone-number` (existing-numbers section); `verification` -> `/verify-business`; `credits` -> `/billing?tab=credits` (opens Add credit); `invoice` -> `?tab=statements`; `usage` and `spend` -> `?tab=usage`; `setup` -> `/settings/business?mode=...`. All carry the query. Test consoleRouteRedirects.

---

## 9. Credits & billing: `/billing` (`?tab=credits|usage|transactions|statements`)
**Files**: `billing/BillingScreen.tsx` and its panels. **Who**: `wallet:read` (staff see balance, transactions, what calls cost); `billing:read`, owner only (spending, fee, auto top-up, warning email, partner link, statements, voice comparison). No `wallet:read`: one refusal sentence.
**Reached**: sidebar, credit and trial items in the top bar, credit strip, every "Add credit" link. `tab=credits` opens the drawer and is followed if the address changes while open (`:149`).

**Keep**
1. **Header states**: balance loading; failed + retry; not prepaid (`InvoicedAccount`: title and two lines); prepaid (`WalletHero`).
2. **WalletHero**: run-out alert, day-one notice, low notice (each with its sentence and Why); Calling credit figure that flashes on change; You owe + "Your next top-up clears this first." + Why; days left / over a year + about ₹x a day; minutes per voice; "₹x expires on <date> if unused"; free-trial line with its end; Add credit.
3. **Unfinished payments**: hidden when none; loading; failed; each: amount, outcome (Still settling, Verifying, Never finished, Did not go through, Being checked), started, line, Details, reference; Try again (only retryable) + Is it safe?
4. **Owner's folds, each showing its state while closed**
   - **Auto top-up**: online-payment-off state; On/Off and subtitle with amounts; off reason; payment method, Withdraw approval, UPI Autopay / Card, Approve a payment method, window notes; three amounts with suggested threshold, maximum, used this month; expiry sentence; switch; Save amounts; field problem; add-mobile-number link; How this works; recent automatic top-ups; withdraw dialog.
   - **Low-credit email**: state, amount, two format errors, off at 0, Save, Use WHYB Voice's, sentence.
   - **Partner link**: Made / Not made, reward sentence or not final yet, terms link, code + copy, Make my link, refusal.
5. **Monthly platform fee** (owner; hidden when off with no charges): price line + Why; switched off; trial free; waived; outgoing calls paused + Why; month owed, pay by / unpaid since, grace; Pay button through its stages; bank transfer panel with reference; received; "Do not pay again"; failed; month table.
6. **View switch** Usage / Transactions / Statements, kept in the address.
7. **Usage**
   - Your credit, by purchase: owed bar + Why; credit left, each voice rate, Spent first, bought, expiry.
   - Spending 7/30/90 days: up to 5 figures (zero ones hidden), daily bars with Show as table, calls by agent (sortable), empty.
   - What each result cost 7/30 days: spent, per answered call, per lead, per goal or Choose your goal, billing step, tip.
   - This month: owner-only refusal; cap-reached alert with the Raise my limit anchor; minutes left (not prepaid); figures; plan minutes meter; cap meter; charges fold (plan fee, extra usage, per voice, AI model upgrade, total, Change AI model); By agent and by call fold with month picker: 4 figures, basis + Why, residual difference, by-agent table with share bars and links, costliest calls with links and "n most expensive, of m".
   - Your spending limit: state, in force, plan, used, meter, minutes + spend, Save limit, plan-default line, Why, result, view-as refusal.
   - Where your credit went, month / all time: donut, added, expired, empty.
   - Voices and rates fold: Clear or Studio comparison (your rate, minutes left, this month, what you get, best for, which is right, not open yet + why, Open your agents); What calls cost with its facts (some appear only when the rate card has them).
8. **Transactions**: Download CSV / Nothing to download yet; 4 kinds; table: when, what (expands to which purchase paid), amount, balance after, Receipt drawer with print; filter-empty; "Your latest n entries. Ask us for older ones."; empty.
9. **Statements**: owner refusal; table: month (so far), number, total, added, spent, expired, calls, Open; Show earlier months; drawer with the document and print; print failed. Printed documents keep their own plain look.
10. **Add credit drawer**: owner refusal; loading; restriction; payment outcome (approved, added, taking longer); unverified "Do not pay again"; failed; blocked; order panel with reference, GST sentence, Pay now; bank-transfer card with mail link; monthly-minutes helper + suggestion; packs with minutes per voice, "Fits your month", Other amount with limits; rate lines, future rates, expiry, Details; "You pay ..., no GST added"; Continue / Get payment details.

**Wrong today**: balance, three setting folds, fee, unfinished payments and the view switch stack before any usage; Usage is nine blocks in one column; Add credit is not at the page's top right; money in, money out and settings share one look; the title is cut in the bar.

**Change**
```
Credits & billing                                              [Add credit]
₹4,210 of credit. About 12 days left.
(unfinished payment / fee unpaid / calls stopped: one panel each, chip + button)
[Usage] [Transactions] [Statements]
+ Spending: figures, bars, by agent ----+ + Calling credit: balance, minutes, expiry, owed +
+ What each result cost ---------------+ + Auto top-up / Low-credit email / Partner link  +
+ This month + charges + by agent/call + + Monthly platform fee --------------------------+
+ Where your credit went --------------+ + Your spending limit (Usage view) --------------+
+ Your credit, by purchase ------------+
+ Voices and rates --------------------+
```
Summary from `useWallet` (`formatINR(balance)`, `runwayLine`); run-out, day-one and low use `HERO_COPY` unchanged. Not prepaid: the "Moving to prepaid calling credit" panel first and NO Add credit button, as today. On a phone, Calling credit comes first, before the switch. The side column stays beside all three views, as the header does today. One deep green for the daily money bars (money is not a result). Donut: four calm series colours set once in the scope. By-agent rows carry the agent square.

No new reads. **Tests**: billingViews, billingShortCopy, billingTabLink, billingAuditFixes, credits, creditTermCopy, payments, topup, flatRateCardCopy, workedMonth, voiceNotOffered, accountSettings, deepAuditD1, billingDocuments, a11y. `components/marketing/pricing/billingMockups.tsx` re-draws this screen for /pricing. `lib/voiceMinutePrice.ts` imports `billing/lots.ts`: do not move it. **Risk high** (money, payment stages, states the recording cannot show), **size L**. Three steps: header + side column; Usage; Transactions, Statements and the drawer.

---

## 10. Integrations: `/integrations` (hash `#whatsapp`)
**Files**: `IntegrationsScreen`, `ConnectedAccounts`, `EndpointList`, `DeliveryLog`, drawers and forms, `whatsapp/*`. The WhatsApp section lives HERE, not on `/integrations/developers`. **Who**: owner; view-as refused for connecting; viewing a sent payload needs `calls:read_raw`.

**Keep**
1. Two restrictions when they differ.
2. **Accounts your agents use**: Google Calendar, Google Sheets, Zoho CRM, HubSpot: logo, purpose, Not available yet, every connected account with Check (+ result sentence) and Disconnect, Connect X / Connect another, sign-in states, "Connected" notice, "We open only the sheets you pick.".
3. **WhatsApp from your own number**
   - Loading, failed; PIN notice shown once; not switched on yet / weekly limit.
   - "How do you use WhatsApp for your business today?" 3 choices (one conditional); connect flow: have-ready list, what-happens list per choice, Meta prices link, closed / failed notices, Paste a key instead, waiting, "window did not open", getting ready.
   - Provider key guides (3 providers, numbered steps with menu path, note, paste button); "Use a key from your provider instead".
   - Connected: name, number, quality, state, Disconnect dialog; 4 set-up steps, Finish set-up, failed-step words; Finish in Meta checklist (card; name approved / in review / declined).
   - Templates: Add a template form (title, Meta name, kind, language, body, counter, Insert a blank, problems, blank names and examples, preview, send); not reached Meta + Send them again; list with state, language, kind, Written by WHYB Voice, Read/Hide, Send again, blanks, rejection reason, category-moved notice.
4. **Keys**: Add a key form (5 kinds with hints, name, Razorpay Key ID, secret shown once); none yet; each: name, provider, last four, Replace inline, Check, Disconnect dialog (3 sentences).
5. **Send results to**: tip; Add destination drawer: 3 kinds; webhook (11 events, Tick all, unknown-events line, recording link, transcript redacted / unredacted with warnings); sheet (chooser, tab, events); LeadSquared (host, keys, result field, extra fields); signing secret shown once + tip; list: address, kind, Off, Not connected, sends, with full phone numbers, key line, old key until, Change drawer (incl. stop sending full numbers), New signing secret dialog + drawer, Stop dialog "This cannot be undone here."; stopped line; empty + Add your first destination; options failed + retry; "Another CRM? Use Zapier, Make or Pabbly."; API keys link.
6. **Recent deliveries**: paused bar per destination + Resume + result; filters: destination (loading, failed), result (5), event (11); Send a test; table: event, Test tag, result, next try, Send again, tries, when, View/Hide or "—" with its reason; payload panel with warning and cut-short note; refusal note; empty.

**Wrong today**: five long sections, WhatsApp set-up in the middle pushing destinations far down; connected and not connected accounts look the same; two equal main jobs (connect, send).

**Change**: summary "2 accounts connected. Results go to 1 place." from `useCredentials` and active `useEndpoints`; "1 is paused." when so. Header action **Add destination** (moves from its section, same disabled reason). Main: Accounts (logo, name, chip green Connected / grey Not connected, button), WhatsApp, Recent deliveries. Side: Keys. **Send results to stays a full-width panel**, because its four columns and three buttons do not fit 372px without hiding something; put it second, above WhatsApp. Delivery results: green Arrived, amber Trying again and Kept while paused, red Did not arrive, grey Not sent.

**Tests**: integrationsEndpointStop, integrationsLeadSquared, integrationsPayload, integrationsResendRotate, integrationsSheets, integrationsViewAsLinks, whatsappConnect, oauthReturn, deepAuditD1, auditW7, accountSettings, agentActionsConfirm, responsive (DeliveryLog), contrast. `agents/actions/AccountRow.tsx` uses `useAccountSignIn`. **Risk medium-high**, **size L**.

## 11. API keys: `/integrations/developers`
**Files**: `DevelopersScreen`, `presets.ts`, `api.ts`. **Who**: owner only; others see the header and the reason. **Reached**: the link on Integrations (no sidebar entry).

**Keep**: Back to Integrations; description; **API keys**: 90-day tip, Make a key, errors, none yet, each: name, Working / Expires soon / Expired / Revoked, prefix, permissions in words, dates, last used, last 24 hours requests and refused, slowed down, Renew, Revoke dialog; **Recent requests** (100): filter per key, Refused only, status, method + route, time, ms, answered from the first try, key name, problem code > What to do, reference, empty, error; **First request**: tip, copy command, Idempotency-Key line, Webhooks link; make drawer (name, 5 presets, agents when more than one, addresses, rate, "We will ask for the code we email you."); new key shown once with its warnings.

**Wrong today**: keys, log and help in one column with equal weight; a refused request is hard to spot.

**Change**: summary "2 keys working. 14 requests refused in 24 hours." from each key's `state` and `health.failed_24h`. Main action Make a key. Main: keys, requests (green / red status chip). Side: First request. **Tests**: developersActivity, developersPresets, linkTokenReferrer, a11y. **Risk low**, **size S**.

---

## 12. Agreements: `/agreements` (hash `#accept`)
**Files**: `page`, `Readiness`, `documents`, `AcceptPanel`, `_ui/WhyTip` (also used by ai-assist, quality, breach, privacy notice, data rights, do not call). **Who**: all read, owner accepts. **Reached**: sidebar with its badge, blocked-call links.

**Keep**: loading; failed; Ready to make calls / Outgoing calls blocked; verdict; **Before calls can start**: rows with Your move / Ours to do / Not available yet / Coming up / Done and reason + next step in the tip; up to two action links (accept, verify, confirm numbers with anchor); "Incoming calls still work."; "Nothing else is blocking calls." + More; **Agreements to accept**: one of three sentences, drafts notice, each document link (new tab), state, headline when changed, accepted when and by whom, in force from / no start date; accept panel: all accepted + More, refusal, statement, tick, record note, Accept n agreements, error; **Also published** (hidden with none).

**Wrong today**: the action is detached from the row it serves; documents and to-dos look the same; narrow column.

**Change**: the summary sentence IS the server's verdict, word for word, with the status chip beside the title. Main: Agreements to accept with documents and statement. Side: Before calls can start (amber Your move, grey Ours to do, green Done), Also published. Top-right action = the existing first action link, shown only when there is one; the second link stays in the side panel. No second accept button.

**Tests**: agreements, simpleCopyLegal, a11y. **Risk medium (legal words)**, **size S**.

## 13. Verify your business: `/verify-business` (hashes `#calling-numbers`, `#step-<id>`; `?provider_ref=`)
**Files**: `page`, `Steps` (941 lines), `CallingNumbers`, `PhoneNumbersNext`, `DltRegistration`, `About`, `copy`. **Who**: all read, owner acts; on a trial shut with a notice.

**Keep**
- DigiLocker return: checking, failed, not finished + Check again, expired, already recorded. Record failed + retry.
- Outgoing summary: open / paused / opens after these steps, incoming still works, verdict, What we said, next sentence, Go to step n.
- Trial lock + Add credit to go live.
- Steps: n of 4 done, strip, restriction, each step's pill, needed line and Next marker.
  1. Details: saved facts, change fold, form (legal name, type, GST yes/no, GSTIN + error, owner), Save details + waiting reasons.
  2. Certificate: file with kind, date, status, View, blocked-window sentence, replace, kind choice, upload progress, verified / in review locks.
  3. Owner: locked line + masked ID; opens after; why we asked; PAN or DigiLocker; PAN file, PAN, mask and deletion sentences, How we use it, Send for review; DigiLocker sentences, Aadhaar / PAN, Continue; not ready / down + Contact us.
  4. Pledge: text, accepted on, changed since version, tick, Accept; load error + retry.
- **Calling numbers** (only when it applies): confirmed list + Change, no number yet, three notices, ticks, missing warning, statement, Confirm numbers, Keep these numbers, "WHYB Voice registers them with the telephone company for you.".
- **Phone numbers in your business's name** (hidden when not available; 6 sentences). **DLT** (only when recorded) with "Not needed to make calls", Details. **About verification** accordion (2 to 4 items).

**Wrong today**: status notice, step list, cards and accordion all in one column; done steps stay as tall as the current one; step pills are small dots; the current step does not lead.

**Change**: summary "2 of 4 steps done. Next: upload the business certificate." from `stepStatuses` and `nextSentence`. Main action "Go to step n" (existing link). Main: steps in one panel, current step marked by the filled green number, done ones by a green tick. Side: Outgoing calls (green Open, red Paused, amber After these steps), Calling numbers, Phone numbers, DLT. When a calling-number notice says calls are paused, that panel comes first in the main column. About stays at the end, full width. Every step's content stays visible as today.

**Tests**: verification, verificationVerdict, verifyBusinessAccess, callingNumbers, dltRegistration, kycCertificateKind, ownNumbers, billingAuditFixes, glossary, clientSettingsCopyLength. **Risk high** (law, uploads, return flow), **size L**.

## 14. Do not call: `/do-not-call`
**Files**: `page`, `Complaints`, `NumberField`, `ConsentPosture`, `SuppressedList`, `RestoreDialog`, `copy`, `sources`. **Who**: everyone checks; owner adds, removes, restores.

**Keep**: description + live-check sentence; restriction; **Complaints** (hidden with none): number, state (4), by date, Send proof (WhatsApp or mail), Why; **number box**: one or many, Enter checks one, count line, empty alert, reason (4 with notes) only when numbers are typed, over-limit line, Check, Add n numbers, verdicts (invalid, suppressed here / everywhere, clear), add result (3 counts, totals only + Why); **consent switch**: hint, saved tick, on/off sentence, "Leaving this off is not permission to call strangers.", Why, restriction, errors; **list**: count or latest 500, sort, number, blocked for every account, reason, added, Remove / Restore / lock reasons, both dialogs (recorded evidence with quote, when, open the call; two grounds; note with counter; the law sentence), empty.

**Wrong today**: check box, switch and list carry the same weight; complaints with a legal date look like ordinary rows; locked rows are grey sentences in the action column.

**Change**: summary "312 numbers your agents never dial." from the list; at the 500 limit drop the number and keep the table's own line. `DNC_KEPT.liveCheck` directly under it. No header action: Check stays in its box, the first panel. Main: check/add, list. Side: Complaints first (amber Proof needed, red Proof not accepted, blue Proof sent, green Closed), then the consent switch; on a phone Complaints stay on top as today. Verdict chip: red on the list, green clear.

**Tests**: dnc, deepAuditD1, simpleCopyLegal, a11y. `components/marketing/security/mockups.tsx:163` re-draws it. **Risk medium**, **size M**.

## 15. Messaging consent: `/messaging-consent`
**Files**: `page`, `ConsentLookup`, `Verdict`, `RecordConsent`, `consentForm`, `HowItWorks`, `copy`, `statusCopy`. **Who**: all check, owner records.

**Keep**: two description lines + tip; Record an answer (opens the drawer with the checked number carried over; hidden when refused); restriction; number check, missing error, verdicts (yes, expired, stopped, declined, nobody asked, unreadable) with source, date, until / lapsed, quote; Record what they said under a "no"; the 365-day line and the five rules; drawer: intro, number, yes/no with hints, which no, how do you know (list differs for a yes), not-on-behalf line, call ID, evidence fields per source, blocked reason, record, result verdict.

**Wrong today**: an almost empty page with one input; rules folded although there is room; the answer is a tinted bar, unlike other screens.

**Change**: summary = the existing first line (no read gives a count: do not invent one); "This is a separate permission from calling." stays under it. Main action Record an answer. Main: check panel, verdict with chip (green Yes, amber expired, red No, grey unknown). Side: How this record works, open on wide screens.

**Tests**: messagingConsent, messagingConsentVerdict, wireLookup, contrast, simpleCopyLegal. **Risk low-medium**, **size S**.

## 16. Data rights: `/data-rights`
**Files**: `page`, `RightsDesk`, `RememberedCallers`, `Register`, `SubjectExport`, `Erasure`, `fields`, `copy`, `deskCopy`, `_ui/CountChips`. **Who**: owner; staff read what they may.

**Keep**: description + Why with the Data Fiduciary term; Export someone's data, Erase someone's data with reasons; two restrictions; **Requests from your customers**: 90-day Why, Log a request drawer (5 kinds, 6 channels, number, date), counts line, each: kind, channel and day, clock pill, code with its reason, erasing line, Export / Erase, answers per kind, Can't confirm who they are, error; empty; **What your agents remember**: How?, off / nobody / list (name or last four, agent, calls, last day, outcome), newest only, Forget + dialog; **Erasure requests**: tip, newest first, empty, three states, filed / done, show / hide certificate, request ID, number code + Why, running, no-certificate warning + copy, certificate (figures, dates, erased, not erased with authority, vendor copies, save), what an erasure cannot do, list-limit line; export drawer (ready, counts, erased-on line, kept by law until, save); erase drawer (four sentences, check whose record, counts, nothing held, typed ERASE, already open).

**Wrong today**: the header has a neutral and a danger button of equal size and no main one; an overdue request is only a word at the end of a row; three lists look the same.

**Change**: summary = today's counts line, "2 open · 1 due soon · 0 overdue" (`useRightsDesk`). Main action Log a request (moves up, same drawer); Export and Erase stay beside it as plain buttons, Erase with red text. Main: requests (red overdue, amber due soon, grey days left, green Answered), erasure register. Side: What your agents remember.

**Tests**: dataRights, auditY6, deepAuditD1, helpAndShell, simpleCopyLegal. **Risk medium-high** (irreversible action, law), **size M**.

## 17. Your privacy notice: `/caller-notice`
**Files**: `page`, `FillPanel`, `ShortNotice`, `useBlankValues`, `components/noticeDocument`, `lib/noticeDraft/*`. **Who**: all.

**Keep**: description; Copy; menu with .txt and .md; Print or save as PDF; print failed; disclaimer; blanks checklist with Fill in / Edit jumping to the field, folded by default under 1024px; "Saved on this device only. Not sent to us."; Clear what I typed; nothing listed + Why; Not said at the start of a call: guarantee, obligation + Why, agents per group; the editable document (`data-blank-field`); short notice: language choice, its disclaimer, copy, download, WhatsApp share, text with `lang`; an operator's typing is never stored.

**Wrong today**: document and panels share one cream surface, so the paper does not read as paper; progress is not stated.

**Change**: summary "3 of 7 blanks filled." from `blankKeys` + `values`, or the existing description when there are none. Main action Print or save as PDF. Document on white, side content in white panels, short notice below. The document's own type and printed look do not change.

**Tests**: callerNotice, callerNoticeBlanks, simpleCopyLegal. **Risk low**, **size S**.

## 18. If data leaks: `/breach-playbook`
**Files**: `page`, `copy`. **Who**: all.

**Keep**: description; not-advice line; six numbered steps: title, Why, line, when, and one of Copy the record sheet / Copy the message to customers / Open Data rights / Tell WHYB Voice.

**Wrong today**: the time limit, the most important fact, is a plain line; actions hang under each step.

**Change**: summary = the existing description; the not-advice line directly below. One panel, six rows: number, title, line, time as a chip (red "Now", amber others), button at the right. Tell WHYB Voice stays in step 1, which is already at the top.

**Tests**: a11y only. **Risk low**, **size S**.

---

## Order I would convert
1. **If data leaks** (smallest; proves title, summary, panel, chip, one `h1`).
2. **Call notices**, **AI model**, **Line protection** (rows and switches).
3. **Team** (table, dialog and menu inside the scope).
4. **API keys**, **Messaging consent** (drawers).
5. **Your privacy notice**.
6. **Do not call**, **Data rights**, **Agreements** (words already pinned by tests).
7. **Alerts**. 8. **Integrations**. 9. **Business profile**. 10. **Verify business**.
11. **Billing**, in three steps.
12. **Lead details** last, once the new tokens have been seen on a coloured fold.

Small and text-only first, so a mistake is cheap; money, uploads and campaign code last, when the kit is settled.

## Missing from the shared kit
1. `PageHeader` as the page's `h1` with summary and main action, and the top bar dropping its own `h1` on converted routes.
2. A two-column page frame (1fr + 372px, one column under 1024px, reading order kept).
3. The soft chip for `StatusPill` inside the scope. Today it is a dot + word (D-771), because the founder rejected a capsule on the trial item on 14 Oct. The mock he has now chosen uses chips, so it wins for results and states; the top bar's trial item stays plain text. Needs a decision-log line.
4. `Section` as a white panel inside the scope, without turning a `Section` nested in a panel (templates, key guides, `headingLevel={3}`) into a box in a box.
5. The scope on overlays (drawer, dialog, menu, popover, toast).
6. The agent square, and a person's round initial.
7. A sticky jump list with state chips (business profile).
8. `docs/design/REDESIGN-2.md` ("no box by default") and `docs/UX-DOCTRINE.md` §1 (one primary surface, cards only for jobs) disagree with white panels everywhere: update them with the first conversion.

## Questions only the founder can answer
None that block. Decided here: legal pages get the new frame and chips but no new words; printed statements, receipts and the privacy notice keep
their own look; these screens say "WHYB Voice" throughout, including legal text, and this redesign does not rename it.

## Bugs seen on the way (not fixed)
1. **Broken link**: `breach-playbook/page.tsx:67` links to `href("/data-rights")` with no `/c/<slug>`. `href` only adds the view-as marker (`lib/api/session`), and no `/data-rights` route exists, so "Open Data rights" goes to the not-found page. Only the a11y test covers this page.
2. The top bar cuts the page name ("Credits...") at 1440px (`ClientTopHeader.tsx:81`, one-line clamp).
3. `alerts/TeamList.tsx:258` "Connect WhatsApp" opens Integrations at the top, not at `#whatsapp`.
4. `lib/api/autoRecharge.ts:95-96` says "auto-recharge" while the screen says "Auto top-up".
5. `caller-notice/page.tsx:80` and `ShortNotice.tsx:61` show a failure with no Try again, unlike the other screens.
6. `messaging-consent/copy.ts:45` says "Call ID from the Calls page"; the sidebar calls it "Call logs".
7. `do-not-call/SuppressedList.tsx:198` has "500" written by hand beside `DNC_LIST_LIMIT`.
8. Meaning that is only in a hover `title`, so a phone cannot read it: the add-result counts (`do-not-call/NumberField.tsx:237`), "No copy kept: ..." (`integrations/DeliveryLog.tsx:380`), the number code's reason (`data-rights/RightsDesk.tsx:214`).
