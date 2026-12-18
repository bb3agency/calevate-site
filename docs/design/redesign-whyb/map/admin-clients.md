# Lane `admin-clients`: map for the WHYB redesign

Code read: branch `ui/colour`, `apps/web/src/app/admin`. `T/` below means `apps/web/src/app/admin/tenants/[tenantId]/`.
Read only; nothing was changed or run. Keep lists are from the source; photos were used only to judge the look.
Photo warning: `before/admin.png` is an ERROR PAGE, so there is no usable "before" of the clients list (see Bugs 1).

Frozen, not in this map: `T/campaigns/**`, `T/campaign-setup/**`, `T/CampaignSetup.tsx`, `T/DltRegistrationPanel.tsx`
(that panel is rendered only by CampaignSetup).

---

## 0. What every screen here shares

### 0.1 Who sees them, and how they arrive
Operators only (admin session, two-step verification, idle sign-out). No trial/paying view of the operator: trial and paid
change what a screen SAYS about the client. Writes are gated per act by `useAdminAccess(permission, action)`; a refused
operator still sees the screen, with controls disabled and `RestrictionNote` saying why. Permissions used here:
`admin:tenants`, `ops:manage`, `billing:comp` (grant, make paid, "converted"), `agents:write`, `platform:config` (engine name only).
Arrival: sidebar "Clients" and "New client", Ctrl K palette (its tenant entries come from `tenantSections.ts`), the bell,
Client health / Holds / Payments / Identity reviews links, Pip links.

### 0.2 Client shell, above every `T/*` page (`T/layout.tsx`, `T/TenantShell.tsx`, `T/tenantSections.ts`)
**Keep list**
- Top-bar crumb "Clients > {client}" (admin `layout.tsx:501`), name only once read.
- Header: client name as the page's ONE `h1`; status pill (active ok, suspended warn, churned stop, others neutral); "Capped" pill (stop).
- Meta: `/c/{slug}` · plan label · business type (only when set).
- `OnboardingNote` (status `onboarding` only): "Onboarding until: ..." list, or "Setup is finished..."; nothing while unread.
- "Credit left" line (only when `credit_inr` is defined and plan is not managed): minutes per voice, rupees, "Overdrawn:", "not in a pack yet", "On trial", "—" (`components/admin/credit.tsx`).
- "View as client" button (opens `/admin/view-as?slug=`).
- Section nav: 9 groups (Overview, Agents, Numbers, Campaigns, Money, Compliance, People, Settings, Activity) and a second row for
  Money (Credits, Commercials, Spend, Invoice), Compliance (Identity & approval, Before their first call, DND scrub, Campaign setup),
  Settings (Business details, Lead details, Feature flags, Language model, Call handling, Account state, Closing the account).
  `aria-current="true"`, `/invitations` counts as People, row scrolls sideways and brings the open item into view.
- States: skeleton; `ProblemNotice` + retry; erased client (404 on `/closure` only) -> "Erased client" / "Client not available" header, "Erased" pill, its sentence, no nav.

**Wrong today**
1. The client name is drawn twice within 80px (crumb and h1), then a third title follows (the page's h2, close in size to the h1).
2. Two tab systems stacked (underline, then grey pills), neither looks like the reference's selected state.
3. The header runs full width but pages stop at `max-w-3xl` / `max-w-5xl`, so right-hand buttons do not line up ("View as client" vs "Record a payment").
4. Everything sits on one cream ground separated by hairlines; colour is only a 6px dot.
5. Credit is three figures in one run-on line.

**What changes**
```
[crumb in top bar: Clients > name]
Sri Lakshmi Motors [Active] [Capped]     Clear 120 min · Studio 80 min  ₹1,250.00     [View as client]
/c/sri-clinic · Trial · Clinic           (Onboarding until: ...)
Overview  Agents  Numbers  ...           <- one row, selected = green-tint row
  Credits  Commercials  Spend  Invoice   <- second row, same shape, quieter
-------------------------------------------------
Page title (big)  one summary sentence            [main action]
[white panel] [white panel]
```
Name stays the h1 at 18-20px; the PAGE title below it is the big one, still h2 (a test pins one h1 = client name).
All pages use one width, full rail. Credit stays plain text (founder rule 4).
Chips: active green, suspended amber, churned/capped/erased red, prospect/onboarding grey.

**Campaigns**: this shell also sits above the frozen campaigns and campaign-setup tabs. Restyle it by the route's
`data-look`, not globally: on those two routes it must fall back to today's look (see Questions 1).
**Tests**: `adminTenantLayout`, `adminImpersonationGrant`, `adminCampaigns` (nav order), `adminCommandPalette`, `a11y`, `responsive`.
**Risk** medium (every T page sits in it). **Size** M.

### 0.3 Colour meaning used on all my screens
- Green chip: active, live, paid, verified, in effect, answers, matches, winner.
- Amber: suspended, staged, change waiting, low credit, held, waiting on us.
- Red: capped, closed, erased, refused, broken now, negative margin, does not match.
- Blue: informational waiting (asked for more lines, submitted for review). Grey: draft, prospect, never, neutral.
- Green deep fill: exactly one main button per screen. Today several screens show two or three filled buttons (noted below); extra ones become bordered.
- Red fill: only closing and erasing.
- Agent squares: agents list, agent page title, numbers "Answered by", spend by agent, last calls on Overview.

### 0.4 Shared pieces and whether campaigns uses them
| Piece | Used by campaigns too? |
|---|---|
| `components/ui` (`NoticeBox`, `ProblemNotice`, `Skeleton`, `FIELD*`, `*_BUTTON`, `StatusBadge`, `FilterChip`, `ScrollRegion`, `RestrictionNote`, `formatIST`...) | YES: scope only |
| `console/section`, `pageHeader`, `emptyState`, `statusPill`, `infoTip` | YES: scope only |
| `admin/kit` (`ADMIN_PAGE*`, `HAIRLINE_LIST`, `LIST_HEAD`, `OffsetPager`, `PagedRows`, `SavedNote`) | YES: admin campaigns tab |
| `arc/feedback` (`ActionButton`), `confirmDialog`, `modalDialog`, `formValidation`, `interior/segmented-control`, `arc/search-field`, `arc/ist-dates`, `arc/calendar`, `interior/pagination` | YES |
| `console/metric`, `checklist`, `emptySketch`, `arc/menu`, `arc/number-field` | YES: scope only |
| `console/dataTable`, `drawer`, `settingRow`, `settingsLayout`, `saveBar`, `chooser`, `typedConfirmation`, `arc/radio-group`, `arc/accordion`, `arc/money-input` | no direct import in the campaign folders; a nested use is possible, so scope them too |
| `leadFields/*` (the notes editor) | YES: campaigns imports it (`CampaignNotes.tsx`), and it draws `CampaignStatusPill` |
| `callHandling*`, `engineCatalogueList`, `invoiceDocument`, `copilot/PinnedCards`, `giveCallersTimeRow`, `heldBackNotice` | shared with CLIENT screens, not campaigns: same look as the client lanes' version |

Portals: drawers, dialogs, menus and tooltips may render outside a `data-look` wrapper. The scope must reach them (attribute on
the body per route, or pass it through), or they keep old colours. This matters most on Credits, Numbers and People.

### 0.5 States every screen keeps
Skeleton while loading; `ProblemNotice` with "Try again"; refused write note; busy/saved faces of `ActionButton`;
"Waiting for the other ... to save"; unsaved-changes guard; step-up verification prompt; offline strip; Pip facts
(`useCopilotSurface`: no visible UI, but the route strings, field ids and facts must survive a rebuild).

---

## 1. `/admin`: clients list
**File** `admin/page.tsx`, plus `admin/NoOwnerAccounts.tsx`, `components/copilot/PinnedCards.tsx`. Home of the admin console.

**Keep list**
- Count sentence "{n} accounts." or "{n} accounts match." (hidden while loading or failed).
- "New client" button; dead button + reason when not allowed or the directory could not be read (`createAccess:117`).
- "Accounts have no owner invited yet" checklist: one row per orphan account, "No owner", "Invite" link; nothing when none.
- "Pinned charts": rename inline (80 chars), move up/down, remove with undo, loading, error, "This chart is not available."; nothing when none pinned.
- Search by name or slug, `/` focuses it; sort (Newest, Oldest, Name A-Z, Name Z-A).
- State chips: Any state, Prospect, Onboarding, Active, Suspended, Churned. Type chips: Any account type, Prepaid, Self serve, Trial. Pressing an active chip clears it. Chips scroll sideways on a phone.
- Columns: Client (name link, `/c/slug` · business type · added date), Plan, Status (+ "Capped", + one hold pill per hold linking `/admin/holds`), Credit left, Last call; row menu: Open, View as client. Cells name themselves to a screen reader.
- Table at every width (scrolls sideways at phone width; founder, 10 Oct 2026).
- Loading; refetch dimming; error; "could not be read, so this is not a list of your clients"; "No account matches" + clear; "No clients yet" + hint; pager "Showing a-b of n", Previous/Next; past-the-end offset corrects itself.

**Wrong today**
1. Page title lives in the top bar, the count alone underneath: no summary.
2. Nine chips in one line, equal weight, two questions mixed.
3. Status is a small dot; holds and "Capped" do not stand out, though they are why an operator looks.
4. Orphans, charts, filters and table are four unboxed stacks with equal gaps.
5. Plan, credit and last call carry the same weight as the name.

**What changes**
```
Clients                                                        [New client]
42 accounts. 1 has no owner invited yet.
[panel, amber mark: accounts with no owner]
[panel: pinned charts]
[panel: search ........ sort
        State: Any Prospect ...   |  Type: Any Prepaid ...
        table: Name/meta | Plan | chips | Credit | Last call | menu
        pager ]
```
Numbers: `page.total` and `useUnfinishedOnboardings` (both already read). Do NOT put "3 held" in the sentence: the page has holds for
the loaded rows only. The bell's held count is another query already running in the shell (`useHeldTenants`); it could be reused without a new route if wanted.
Keep a "Clients" h1: the top bar draws it today (`layout.tsx:548`), so move it, do not duplicate it.

**Shared** PinnedCards also on the client dashboard. **Tests** `adminAccountDirectory`, `adminIdentity`, `changePassword`, `staySignedIn`, `a11y`, `responsive`.
**Risk** medium (title moves with the shell). **Size** M.

## 2. `/admin/new`: new client
**Files** `admin/new/NewClientScreen.tsx`, `NextSteps.tsx`, `shared.ts`. From "New client" in sidebar, list and palette.

**Keep list**
- Sentence "Creates the account and invites its owner, together...".
- The business: name (required, trade-matched placeholder), web address (preview of the derived slug; "Left blank: ..."; "cannot be changed later"; must be chosen when it cannot be derived; server refusal shown at the field), business type cards (label, hint, tick; ⓘ; "Choose the business type."; loading; error).
- The owner: name, email (required), mobile; "Their invitation is sent when you create the account."
- "Create and invite"; refusal sentence; `ProblemNotice`. Pip can fill all six fields.
- After: "Account created and owner invited" (live address, status, email), "What happens next" with six steps and their links (trial terms, view as client business settings, identity, commercials, number/pledge/no DLT, test call by hand), "Open client", "Back to clients".

**Wrong today** title only in the top bar; type cards have 16px-ish corners beside 6px fields; long single column, button far below; on success six steps share the same icon, so done and to-do look alike.

**What changes** Two panels side by side on desktop ("The business", "The owner"), type cards full width below, "Create and invite" at the end of the form (it is a form: the action belongs after the fields, not top right). Chosen type = green tint + tick. Result page: green notice panel, then the steps as a numbered panel with a link per row.
**Tests** `newClient`, `slugDerivation`, `deepAuditD1`, `a11y`. **Risk** low. **Size** S.

## 3. `/admin/view-as?slug=&path=`: hand-off
**File** `admin/view-as/page.tsx`. Every "View as client" link lands here, then leaves in the same tab.
**Keep list** strict slug/path check; "This link does not name a client" + accounts list link; "Opening {slug}" + "The client's console opens in this tab."; failure `ProblemNotice` + "Try again"; starts once by itself; the grant travels in the URL fragment.
**Wrong** bare heading on an empty page. **Changes** one centred white panel; no logic touched.
**Tests** `adminImpersonationGrant`, `adminTenantLayout`, `callMistakes`, `qaSampling`. **Risk** low visually, do not touch the code path. **Size** S.

## 4. `T/` Overview
**Files** `T/TenantDetail.tsx` and `AccountStateBanner`, `NoOwnerBanner` (+ `OwnerInvitePanel`), `BusinessTypeBanner`, `HoldsBanner`, `HealthSummary`, `UsagePanel` (+ `CostBreakdownList`), `MarginPanel`, `BusinessCopyPanel`, `KnowledgeQueue`.

**Keep list**
- Banners: suspended (amber, "Account state", ⓘ); closed (red, "Closing the account", ⓘ).
- No owner: check failed line; "The owner has been invited and has not joined yet. See the invitation"; or warning + full invite form (name, mobile, email, Create invite; refusal; pending-invite conflict with list, "Send this invite again", "Cancel this invite", "Send it again", "Cancel the unused invite"; sent notice; "Whoever opens it becomes an owner").
- Business type not confirmed: select, Confirm, suggestion + reason, "Asking for a suggestion...", "Suggest again", ⓘ, confirmed line.
- "Waiting on us" holds: per hold label, status, action link, ⓘ with what it blocks and the remedy; "Inbound answering is unaffected."; unknown-hold fallback.
- What is wrong now: trial pill + "Campaigns and live calls open once they add credit."; all clear line; per health signal pill, label, count + meaning, link, causes with links; credit low / used up; credit unreadable; calls unreadable; line problems unreadable / open; "{n} of the last 5 calls failed".
- Credit and activity: Credit left (+ other voice, rupees, days of runway), Calls (7d), Live agents + "Open agents", Last call.
- Last calls (5): agent, incoming/outgoing, length, status badge, time; "All calls"; empty; error.
- Quick actions: View as client, Record a payment (prepaid), Pause / Reactivate the account.
- Usage · month: cost to us, Pip cost + actions, calls + minutes, free test minutes left; six-line cost list + total; trial line (days left, cost since it began); "Open spend"; ⓘ.
- Margin · month: revenue, our cost, trial calls we cover, margin (red + "Below cost this month"), margin %, minutes/calls line, fold "Cost by overage rung" (three rows).
- Business examples: "Still learning" + Retry; last written, "Write again at our cost", cost, last run, what failed / left out, caller noun, six capability rows with AI's judgement / Yes / No and "Set by us".
- Knowledge awaiting approval: per document name, version, parts, kind; Preview/Hide with numbered parts; Reject... with required reason and permanence sentence; Approve; empty; "Going live" list; errors.
- Each of the last five blocks has its own `PanelBoundary` ("could not be shown", Try again).

**Wrong today**
1. About ten stacked blocks of one weight; "what is wrong" can sit below a whole invite form.
2. Credit appears three times (shell, metric, problem row), cost twice (Usage, Margin).
3. Figures of five sections look identical; nothing marks trouble.
4. Quick actions are three text links under the fold.
5. No page title or summary.

**What changes**
```
Overview  2 things need a look. 12 calls in the last 7 days, 2 live agents.   [Record a payment]
wide column                                    side column (340px)
[banners, if any]                              [What is wrong now]  chips + link per row
[Credit and activity: 4 figures]               [Waiting on us]      holds
[Last calls: agent square, direction, length,  [Quick actions]
   status chip, time]                          [Business type / owner invite, if needed]
[Usage] [Margin] side by side
[Knowledge awaiting approval / Going live]
[Business examples]
```
On a phone the order is: banners, wrong now, waiting on us, owner, figures, calls, the rest. Summary parts all exist:
signals + extra problem rows (same test as `hasProblemRows`), `calls_7d`, `live_agents`. Say nothing about problems until every read answered;
"Nothing is wrong" only when `nothingWrong` is true. Main action: Record a payment (prepaid), else View as client.
Keep both cost blocks and the repeated credit (rule 1). Move `hasProblemRows`/`nothingWrong` to a hook so title and panel agree.

**Tests** `adminTenantDetail`, `knowledgePublishQueue`, `adminPanelResilience`, `businessCopy`, `adminAccountFacts`, `rungRenameFallback`, `adminWaitUntilReady`, `adminAuditW5`, `newClient`, `a11y`.
**Risk** high (most panels, most reads, regrouping). **Size** L.

## 5. `T/agents`
**Files** `AgentsScreen.tsx`, `EngineRetirementPanel.tsx`.
**Keep list** title, "Open an agent to change its script, voice or limits."; row = whole link: name, status pill, direction words, language ("no language set"), numbers count, model in use ("reading model...", "could not be read", "not reported"), chevron; loading, error, empty with drawing. "Move agents onto their lines and campaigns": sentence, ⓘ, "Check what would move", outcome list (agent, planned/done pill, reason, script-test line), "Move them" only when something can move, confirm dialog "cannot be undone", nothing-to-move line, errors, refusal.
**Wrong** agents have no face; status dot is lost beside the name; four facts in one grey line; the rare clean-up tool has the same weight as the list.
**Changes** Title + "2 live, 1 draft. ..." from the list itself. One panel: agent square 36px, name, status chip, then Direction / Language / Numbers / Model in aligned columns (stacked on phone). Clean-up tool in its own panel below. No main action exists (agents are built in the client console); do not invent one.
**Tests** `adminAuditW5`, `adminTenantDetail`, `engineRetirementPanel`, `a11y`. **Risk** low. **Size** S. Best pilot for agent squares.

## 6. `T/agents/[agentId]/prompt`: one agent
**Files** `AgentPromptScreen.tsx`, `sections/*` (12), `experimentCopy.ts`. From agents list, Call handling links, Pip. Deep link `?section=live|script|told|voice|model|limits|test`; unsaved guard on the menu.

**Keep list**
- Header: agent name, status pill, "Not on the voice platform", "Change staged", and the sentence saying what a save does. Section menu; "running" badge on A/B test.
- **Live / Voice platform**: cannot be published (headline); already on it (live or idle sentence); never reached it + "Publish to the voice platform" + no-script / test-call caution; result with platform reference and success ripple.
- **Live / Publishing**: precedence rule; "Callers still hear the previous version" + longest parts; staged change (headline, why, when) with "Apply to live calls" and Undo; results; "Nothing staged"; confirmed-running block: headline, time, "Check the voice platform now", copies checked, five verdicts (Script, Opening, Notices, Truthful-answer rule, Voice) as Matches / Does not match / Could not read.
- **Script**: instructions box (min 20), optional note (200), "Save as new version", its consequence sentence; version history (number, Live/In use/Staged/Draft, date, notes, "Roll back to this", confirm with the rollback rule), empty.
- **What it is told**: holder picker (name, kind, status, length, state), "And n more not shown"; holder states (live match, drift verdict, published/checked times); length; caller-memory line; layers accordion (owner, shared or agent-specific, length bar, purpose, full text, copy); "A publish would be refused"; first words, settings, filler lines, tools on/off/ours.
- **Voice**: price-and-persona sentence, ⓘ; headline, "Callers hear now", "Configured", republish notes; voice shelf (platform default, language / man-woman / tone filters, Clear and Studio groups, in use, reason not offered, sample play, "Show every voice", save bar); "How it sounds": speed, and for Studio volume, emotion, model, dictionary id; "Hear it" player; Save settings.
- **Model**: sentence + link to Language model.
- **Call handling**: longest call (in force, worst case cost, seconds, range, "Set cap", results); give callers time; pause; hang up; wait for hello; how long to wait; turn detection; silence; filler lines; background sound; filler delay; re-ask (rows appear only if the engine follows them; every row: value, source, ⓘ, Change, editor, default tick, Save/Close); reply length + "Use the platform setting".
- **A/B test**: state, scoring, start, winner, headline, caveat, coverage; table (Arm, Share, Dialled, Completed, Converted, Rate); gap sentence; "Promote A/B"; "Stop, keep the control"; "New script tests run on a campaign".

**Wrong today** 1. "Live" selected pill is near-black, the only dark shape on the page. 2. "Live" heading, then "Voice platform" and "Publishing" at almost the same size. 3. No agent identity. 4. Verdicts are plain words; a mismatch is easy to miss. 5. Widths jump between sections.
**What changes** Title row: 36px agent square + name + chips, sentence under it. Menu as a left column (`SettingsLayout` already supports it from `lg`), selected = green tint. Each h3 block becomes one white panel. Verdicts become green/red/grey chips, text kept. Main action by section: Publish or Apply (Live), Save as new version (Script); never two filled at once. Script box full width.
**Shared** call-handling rows, voice shelf, `SettingsLayout` with the CLIENT agent page: convert after that lane fixes their look.
**Tests** `agentGoLive`, `agentLiveConfirmation`, `agentVoice`, `promptExperiment`, `promptLayers`, `turnDetectionRow`, `callInsights`, `adminCallHandlingOverlap`, `a11y`.
**Risk** high (live calls; many conditional rows). Style only, no logic. **Size** L.

## 7. `T/numbers`
**Files** `NumbersScreen`, `NumberRow`, `AddNumber`, `ForwardingCard`, `CallLinesPanel`, `components/admin/giveUpDialog`.
Deep links: `?add=<account>` opens the drawer on that account; `?focus=call-lines` scrolls to and opens the limit editor (the bell uses it).
**Keep list**
- "Add a number" (disabled until accounts are read), refusal, accounts error.
- Existing number: per line published number, line kind/carrier, forwards to, forwarding pill, mode, last test, caller ID, two calls at once, quiet since; save-our-number message; none set up; errors.
- Calls at once: client's request (how many, who, when, note, Decline with a reason the client reads), limit + source + ⓘ + Change, account ceiling, editor with range and room hint.
- Number list: number, series, who bought it, our monthly rent, released, "Held by ...", menu (Take it back / Give it up for good), answered-by sentence (amber when nobody answers, with reason), runs-elsewhere sentence, "Answered by" select that saves at once, its result, agents unread; missing platform handle: explanation, id box, "Link and route", results.
- Add drawer: no account set up; account switch; "rented in the client's own name" + documents link; not-in-use and incoming-not-ready notices; use for (both/incoming/outgoing); have one / buy new; spare list (moves from, series, rent), no spare; search by digits, offers, no price = disabled; buy confirm with cost; documents-not-accepted with link.
- Give-up dialog, including "Callers would reach nobody" and "Give it up anyway". List loading, error, empty.

**Wrong** 1. The client's numbers come LAST, after forwarding and limits. 2. "Nobody answers" looks like a footnote. 3. Up to three inline forms per row with no edge between numbers. 4. Forwarding facts are nine equal cells.
**What changes** "Numbers: 3 numbers, 1 that nobody answers." (`held.data`, `answers`) + Add a number. First panel: number list, each row number + series chip + agent square and answerer, red "Nobody answers" chip, select right. Side: Calls at once, Existing number. Request = blue notice on top of its panel. Keep `id="call-lines"`.
**Tests** `adminNumberAttachment`, `callLines`, `adminCloseOnSuccessToast`, `forwarding`, `a11y`. **Risk** medium (deep links, portals). **Size** M.

## 8. `T/credits`
**Files** `CreditsScreen`, `WalletSummary`, `PaidStatusPanel`, `TrialPanel`, `StartTrialForm`, `EndTrialForm`, `TrialTestCall`, `WalletHistory`, `RecordForm`, `CorrectionForm`, `RestatementForm`, `RefundPanel`, `GrantPanel`, `OverrideForm`, `lots`, `fields`, `acts`.
**Keep list**
- Permanence sentence. Minutes left, On the wallet now (+ newest entry), Paid for lifetime, Given lifetime; low-balance notice + ⓘ; "Fix or adjust", "Record a payment".
- Wallet unreadable: no forms, warning, ⓘ.
- Paid account: since/through/reason, or not paid + trial line + "Make paid" drawer (why, optional credit typed twice, consequence, result).
- Trial period: ⓘ; Start / Set new terms / End; facts (days left, until, reason, minutes, cost to us, six-line cost list, erasable date); never had one; unreadable; "Make a test call" (agent, number, confirm, result, none ready). Start form: days twice, minutes, why, erase after, long consequence, live hint. End form: converted (super admin) / stopped, why, consequence, result.
- Wallet history: chips All, Payments, usage, Adjustments, refund, Given. Ledger columns When, Movement, What, Reference, Balance after, Left to take back, menu "Correct this entry". Payments columns Reference, First recorded, Credited, Ledger entries, menu Restate / Refund. "The newest n..." caution. Empty texts per view.
- Credit lots: left of total, frozen rates, opened/origin/pack/id, menu "Sell at another pack's rates"; oldest-first sentence; none; no pack ladder.
- Drawers: fix chooser (correct, restate, refund, grant, reprice); every form's typed-twice field, live amount in the button, caution, duplicate-reference warning, receipts with ids, outcomes, "cannot be undone" wording. Pip may write only the top-up note.
- "If a credit was wrong" card with its three cases. Unsaved guard in each form.

**Wrong** 1. "Minutes left" puts a whole phrase at 26px and wraps to four lines, pushing Given to a second row and the buttons under it. 2. Main action is below the figures, not top right. 3. Money in and money out look the same. 4. Five sections before history, no edges. 5. Low balance is a thin rule.
**What changes** "Credits: ₹1,250.00 on the wallet, about 100 Clear minutes." (`balance_inr`, `minutes_left`) with Fix or adjust + Record a payment top right. Panel 1: four figures; minutes as one line per voice. Row 2: Paid account | Trial period side by side. Panel 3: history; credits green with +, debits ink with -, never colour alone. Panel 4: lots. Last: the help card. Balance amber when low, red at or below zero.
Money warnings, hints and typed confirmations stay word for word.
**Tests** `adminCredits`, `adminPaidStatus`, `adminRefundAndGrant`, `adminTrial`, `adminTrialTestCall`, `adminAuditW5` (lots), `a11y` (three open-form cases). **Risk** high (money, drawers in portals). **Size** L.

## 9. `T/commercials`
**Files** `CommercialsScreen`, `PlatformFeePanel`, `TermsForm`, `termsFormat`.
**Keep list** "Agree new terms" (only when terms were read); platform fee: on/off/no amount, trial exempt, moved to credits, calls paused for unpaid fee, waiver form or waived + Withdraw, each month's charge (month, amount, pill, raised/grace/paid/method, bank transfer reference form while due); terms unreadable warning; state banner; In effect now (only set fields, up to 12); every agreement table (From + "In effect", Until, Retainer, Included, Base, Second, Surcharge, Recorded); ⓘ texts. Drawer: surcharge, campaign calls at once, spend ceiling, minute ceiling, from, until (IST, clearable), number errors, loosening warning, client-cap note, results, step-up.
**Wrong** two filled buttons ("Agree new terms" and "Withdraw the waiver" or "Waive"); fee history pushes the actual terms below the fold; "Moved to credits" history notice has the same weight as a live one.
**What changes** Terms in effect first (panel of label-value), platform fee beside or after it, agreements table last. Summary from `state` copy: "Terms agreed, in effect since 1 Nov." Waive/Withdraw become bordered buttons. Fee pill: paid green, due amber, overdue red, waived grey.
**Tests** `adminCommercials`, `commercialsHistoryRungs`, `adminPlatformFee`, `rungRenameFallback`, `a11y`. **Risk** medium. **Size** M.

## 10. `T/spend`
**Files** `SpendScreen`, `SpendBreakdown`, `T/SpendCapPanel`, `T/CostBreakdownList`. Readiness "Open the cap" lands here.
**Keep list** month picker (never past this month); Revenue, Our cost, Trial calls we cover, Margin ("Losing money:"), Margin %; plan/minutes/calls/trial/retainer sentence + charge basis + cost-currency statement or assumption ⓘ; residual sentence + reason; unpriced rows; cost with no call (rental); Pip cost we absorb + knowledge part; all-in cost list or "used no AI"; "Where it went" Agents | Costliest | Units with counts; columns Agents: Agent, Calls, Minutes, Charged, Our cost (*), Margin + trial; Calls: When, Agent, Direction, Minutes, Our cost, Charged, Model input, Margin / Free trial; Units: Unit, Quantity, Our cost; truncated line; empties; footnote for *. Spend cap: stopped / not capped, directory disagreement + ⓘ, Spent, ceiling in force, ours + "Change on Commercials", theirs, recompute explanation, type RECOMPUTE, button, outcomes.
**Wrong** 1. A wall of qualifying sentences between figures and the table. 2. The cap that stops a client is at the very bottom. 3. Margin loss is only red text. 4. Recompute form always open at full weight.
**What changes** "Spend: ₹x charged, ₹y cost to us, z% margin." from the same read. Panel 1 figures; panel 2 "How these figures are made" holds ALL the sentences (visible, 13px, not folded); panel 3 breakdown with agent squares; side or next: Spend cap with red/green chip; all-in cost. When capped, the cap panel moves to the top.
**Tests** `spend`, `spendCacheShare`, `adminSpendCap`, `a11y`. **Risk** medium. **Size** M.

## 11. `T/invoice`
**Files** `InvoiceScreen`, `components/invoiceDocument` (shared with the client's invoice).
**Keep list** month picker, Print or save as PDF (+ failure line), "Not a tax invoice yet" operator-only list, the sheet: title, number, month, generated, supplier, client, GSTIN, place of supply, line table, usage line, signature line, tax lines, total.
**Wrong** blockers and sheet share one ground; the sheet does not read as paper.
**What changes** Panel for blockers (amber), then the sheet as a white page on the cool canvas. The PRINTED document must not change: scope no colour into it, check print output.
**Tests** `adminInvoice`, `clientInvoice`, `a11y`. **Risk** low on screen, medium in print. **Size** S.

## 12. `T/kyc`
**Files** `KycScreen`, `KycReviewPanel`, `KycRecordForm`, `FactList`, `kycDraft`. Also reached from `/admin/kyc-reviews`.
**Keep list**
- "Our check" pill with gates open/closed.
- Verification review: status, path, legal name, GST, owner, owner ID (masked), PAN check, DigiLocker name and match, pledge version; files (Open, "deleted after review", blocked pop-up message); while waiting: the three PAN steps + Income Tax link, registry number, PAN tick, reason, Approve (needs the tick on document review), Reject (needs a reason), "Either decision deletes the owner's ID file."
- Require DigiLocker: effect on outgoing calls, required/outstanding/completed, why, Require / Stop.
- Our identity check: ⓘ, on-file facts or "Nothing on file", record form (status, entity type, document, registry number with Aadhaar refusal, signatory, evidence, rejection reason when rejected), "is verified today" warning, "This will record" list, block reason, result; unreadable = no form.
**Wrong** 1. Two separate approvals on one page with no visual separation; the decision an operator came for is mid-page. 2. Status is plain text in the review. 3. DigiLocker mismatch looks like any other value. 4. "Approve" and "Reject" sit under a long fact list.
**What changes** Title chip + summary "Submitted, waiting for review" from `record.status`. Panel 1 (blue while waiting): facts left, files and decision right. Panel 2: Our identity check. Panel 3: Require DigiLocker. Mismatch, rejection red; matched, verified green.
**Tests** `adminAuditW5`, `adminWaitUntilReady`, `kycDocumentOpen`, `glossary`, `a11y`; KYC files pinned for glossary terms. **Risk** medium (legal wording). **Size** M.

## 13. `T/readiness`
**Files** `readiness/page.tsx` (rule to screen map), `ReadinessScreen`.
**Keep list** status pill (ours / all theirs / mixed), ⓘ, three groups (Ours to clear, Theirs to clear, Not available yet) with their sentence; each rule: title, reason, next step, "Details" fold with the rule code, link when a screen exists, first of ours is the main button; "Nothing is in the way"; blocked-but-empty warning; loading; error.
**Wrong** the three owners look the same; the pill is the only count.
**What changes** Three panels with a chip each: ours amber, theirs blue, not available grey; all clear green. Summary: "3 things hold up outgoing calls; 1 is ours." from the rows.
**Tests** `adminAccountDirectory`, `a11y`. **Risk** low. **Size** S.

## 14. `T/dnd-scrub`
**Files** `ScrubScreen`, `ScrubForm`, `ScrubResult`. In my route list, though about promotional campaigns; it is its own screen, not the campaign tab.
**Keep list** title and what-this-is-not ⓘ; campaign select (name, status, contacts; auto-chosen when one); none needs one (two reasons); unreadable; gate: expired / none on file / open until midnight; unknown gate; form: provider, reference, run time IST, blocked numbers with live count and limit, retyped reference, block reason, "cannot be edited or removed"; result: opens or not, until when, On the list, Suppressed, Not on this list, Unreadable + explanations.
**Wrong** picker, gate and form are one column of equal rows. **Changes** Panel 1 pick + gate chip (green/red); panel 2 the form; result as a panel with four figures.
**Tests** `adminPreferenceScrub`, `a11y` (form open). **Risk** low. **Size** S.

## 15. `T/members` (and `T/invitations`, which redirects here)
**Files** `PeopleScreen`, `MemberRow`, `InviteRow`, `T/WhatsAppAlertsPanel`.
**Keep list** "Invite somebody"; refusal; Members ⓘ (what each role can do): name, email, joined, leads assigned, never verified, deactivated, role select (saves at once), Remove access drawer (last-owner refusal, consequences, type REMOVE, result with leads still assigned); Waiting to sign up ⓘ: email, role, issued, expires, last sent, times sent, Send the link again, menu Wrong address? (drawer: new address + how you know) and Cancel it (dialog); WhatsApp alerts: receives / withdrawn / nobody agreed, recorded when, cannot send yet + reason, reference, Record agreed, Record withdrawal; invite drawer (email, role + what it can do, result). Loading, error, empty for each list.
**Wrong** three lists with no edges; deactivated and unverified are grey sentences; "Record that the owner agreed" is filled, competing with Invite.
**What changes** "People: 3 can sign in, 1 invitation waiting." One panel each; initials square in neutral tint (colour squares belong to agents); deactivated red chip, unverified amber chip plus their sentence; WhatsApp record button bordered.
**Tests** `adminTenantMembers`, `adminAccountManagement`, `adminAuditY7`, `whatsappAlerts`, `a11y`. **Risk** medium. **Size** M.

## 16. `T/profile`: business details
**Files** `profile/page.tsx`, `BusinessTypeMoved`, `BusinessProfileSummary`.
**Keep list** name; web address locked with why; notice email; business type; type CHANGE ADDRESS when the email changes; refusal sentence; Save changes; result (fields, previous address told, notices moved); after a type change: campaigns/lines picker, "Use the ... details", no-standard-set text, "Review on Lead details"; Business profile: setup steps, ready for calls, hours, addresses, services, other facts, people, legal name, merged answers ⓘ, "Edit as client".
**Wrong** save sits under a confirm box, far from the field; read-only summary looks like more settings.
**What changes** Two panels: "The client's record" (form, Save at its foot) and "Business profile" (read only). "Ready for calls: Yes" green chip, else amber with the messages.
**Tests** `adminAccountManagement`, `a11y`. **Risk** low. **Size** S.

## 17. `T/lead-details`
**Files** `lead-details/page.tsx`, `components/leadFields/*` (shared with the client's Settings, Lead details).
**Keep list** Always captured (six, rename); New ones start with (origin, draft/review, use on campaigns and lines); Campaigns and Inbound lines folds with status and notes editor; operator-only "Move campaigns and lines to a standard set" (type, tick list, confirm, result); waiting/failed draft; refusals.
**Wrong** long unboxed page; the operator-only move tool reads as part of the client's list.
**What changes** One panel per section; move tool last in its own panel. Summary: "4 campaigns and 2 lines, {type} details." Take the look of `LeadDetailsView` from the client lane; add nothing here.
**Campaigns**: its job notes editor (`JobNotes`, `leadNotes` kit) and `CampaignStatusPill` are also used by campaign set-up: scope only, never edit the component.
**Tests** `a11y` and the client lead-details suites. **Risk** medium because of that overlap. **Size** S.

## 18. `T/feature-flags`
**File** `feature-flags/page.tsx`.
**Keep list** "Never a compliance control..." notice + ⓘ; per flag: name, left over / nothing reads it, description, explanation, default, override, in effect + source, why + set at; three positions with hints; why (required); Save; "Afterwards: ..." preview; ⓘ; block reason; changed/unchanged result; unreadable = no controls; none.
**Wrong** every flag shows its whole form open, so the page is long and state is buried; the three states are plain words.
**What changes** One panel per flag, head row = name + On (green) / Off (grey) chip + source; facts and form stay visible beneath, two columns on desktop. Save is bordered until something changed.
**Tests** `adminFeatureFlags`, `adminWaitUntilReady`, `a11y`. **Risk** low. **Size** S.

## 19. `T/llm-model`
**File** `llm-model/page.tsx` (863 lines).
**Keep list** chosen elsewhere: sentence, link (Switch engine or agents), old saved choice + Clear it. Otherwise: platform default, own default, in effect, each with client and our price per minute; retired-model warning; model choices grouped by provider with both prices, difference from now, platform default mark, unavailable reason; follow the platform default; money warning (three points, ⓘ); "This will record" (runs on, charged extra, costs us, scope, undo); type the model name + ⓘ; block reason; saved/cleared.
**Wrong** price facts are sentences inside each option; warning sits between choice and summary; the block reason is far from the button.
**What changes** Panel 1 "Where this client stands"; panel 2 choices, with "Client pays" and "Costs us" right-aligned in each row; panel 3 what will be recorded, confirm, Save. Chosen = green tint. Dearer amber text, cheaper green, words kept.
**Tests** `adminLlmModel`, `a11y`. **Risk** medium (changes a bill). **Size** M. In the current "chosen elsewhere" state this is a small page.

## 20. `T/call-handling`
**Files** `call-handling/page.tsx`, `components/callHandlingDefaults`, `callHandlingRows`, `callHandlingVoiceRows` (shared with client Settings).
**Keep list** pause, hang up, silence, filler lines, filler delay, background sound, re-ask (last four only when the engine follows them); each: value, client's own or WHYB Voice default, agents with their own value linked to `?section=limits`, "and n more", ⓘ, Change + editor; "n more agents have their own settings"; refusal; loading; error.
**What changes** One panel of rows; summary sentence stays. Look comes from the client lane.
**Tests** `callHandling`, `adminCallHandlingOverlap`, `a11y`. **Risk** low. **Size** S.

## 21. `T/lifecycle`: account state
**Files** `lifecycle/page.tsx`, `MovePanel`.
**Keep list** one fixed move (active to suspend, suspended to reactivate) or a state picker for other states, consequence text, reason when required, refusal, result changed/unchanged, link to Closing the account; closed: notice, ⓘ, link, "can still be undone".
**What changes** One panel; current state as a chip in the title; suspend button amber-bordered, not red.
**Tests** `adminLifecycle`, `a11y`. **Risk** low visually. **Size** S.

## 22. `T/closure`: closing the account
**Files** `ClosureScreen`, `ErasurePanel`.
**Keep list** pill (Closed · days to undo / due today, Erased); open account: full consequence text, forfeited credit notice, reason (emailed), type CLOSE, why blocked; closed: date of erasure, closed at, reason, time left, numbers note, "Reopen the account" + ⓘ; reopened notice; old churned accounts; erased notice; Data erasure: unreadable = no form; form with destroy notice, why, exact typed phrase; running / completed with reason, calls, leads, recordings (+ hold date), voice platform copies, "What this erasure did not remove".
**Wrong** nothing separates reversible closing from permanent erasing except text.
**What changes** Panel "Close" (neutral), panel "Data erasure" with a red line at its edge and the only red filled button. No summary invention: use the pill's own words. All wording verbatim.
**Tests** `adminAccountManagement`, `adminTenantLayout` (erased client), `adminWaitUntilReady`, `erasureCompletionRefresh`, `a11y`. **Risk** medium (destructive). **Size** S.

## 23. `T/activity`
**File** `ActivityScreen`.
**Keep list** tamper-evident ⓘ; Acts by everyone / us / the client / automatic; columns When, Action (+ "as the client" pill with tooltip), Who, On (+ id); folded into one cell on a phone; pager Newer/Older; two empties + "Show everyone"; loading, error, refetch dimming.
**What changes** "Activity: 214 acts recorded." from `page.total`; filter above the table inside one panel; "as the client" amber chip; actor as neutral chip.
**Tests** `adminAccountDirectory`, `a11y`. **Risk** low. **Size** S.

---

## Order to convert, and why
1. `T/agents`, `T/activity`, `T/readiness`: small, proves agent squares, chips, tables and panels.
2. The client shell (0.2), with the campaigns exception in place and checked first.
3. `/admin` with the admin top bar (title moves once), then `/admin/new`, `/admin/view-as`.
4. `T/` Overview.
5. `T/numbers`, `T/members`: first with drawers and menus, proves the scope reaches portals.
6. `T/kyc`, `T/dnd-scrub`, `T/profile`, `T/feature-flags`, `T/lifecycle`, `T/closure`, `T/invoice`.
7. Money: `T/spend`, `T/commercials`, `T/credits` last of the three (most money forms).
8. After the client lanes settle shared rows: `T/call-handling`, `T/lead-details`, `T/llm-model`, the agent page.

## Missing from the shared kit
1. Panel: `Section` has no box; needs the white panel form under the scope (title, ⓘ, sentence, action, optional status edge).
2. Agent square with a stable colour per agent id. Nothing like it exists outside marketing mockups. Must be one shared function.
3. Page title block: big h2/h1, one sentence that may hold bold figures, main action right. `PageHeader` caps its sentence and title at today's sizes and is used by campaigns.
4. Two-column page layout (main + 340px side) with a stated phone order.
5. Status chip form of `StatusPill` under the scope; `NoticeBox` must stay a rule, not a tint (`tests/noticeStyle` refuses tinted notices).
6. One table look for `DataTable`, hand-written lists (`HAIRLINE_LIST`) and the two raw `<table>`s (A/B test, invoice).
7. Scope that reaches portals (drawer, dialog, menu, tooltip, date picker).
8. One width for admin pages instead of `max-w-3xl` / `max-w-5xl`; keep text measure on sentences only.

## Questions for the founder
1. The client header and tabs also sit above the Campaigns and Campaign setup tabs. Decided unless he says otherwise: on those two
   tabs everything, header included, stays exactly as today. The cost is a visible change of look when switching to them.
Everything else I decided above.

## Bugs seen, not fixed
1. `before/admin.png` shows "This operator screen stopped." instead of the clients list. Not confirmed, but the likely cause is the
   recording's sample data: `mock.cjs` empties `/v1/copilot/pins` only, so `/v1/admin/copilot/pins` returns made-up charts whose day
   labels are not dates, and `formatDateShort` throws on those. Empty the admin pins too and re-record this page.
2. Behind it, a real weakness: on `/admin` neither `PinnedCards` nor `NoOwnerAccounts` is inside a `PanelBoundary` (Overview's panels are),
   so one chart that cannot be drawn takes down the whole clients list.
3. `SpendCapPanel.tsx`: "Any other blocker on this account is listed above." The panel now lives on Spend, where nothing is listed above; blockers are on "Before their first call".
4. `OwnerInvitePanel.tsx`: "Cancels the link this wizard already issued". It is now on the client Overview; there is no wizard.
5. Agent page title falls back to "Agent" when the agent is missing from the list, with no message saying it was not found.
6. `WalletSummary` gives a whole phrase to a figure slot ("Clear 12 min · Studio 12 min"), so it wraps to several 26px lines.
