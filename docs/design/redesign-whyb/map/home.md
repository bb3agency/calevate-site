# Lane `home`: map (14 Dec 2026, read only)

Paths are under `apps/web/src/`. `[slug]/` means `app/c/[slug]/`. Keep lists come from the source. The only pictures of my
screens available were `ui/dashboard.png` and `ui/performance.png`; `before/` had none of mine yet, so compare with it later.

## 0. Things that hold for every screen here

**Shell around every screen** (shell lane owns it; listed so nobody drops it when the page title moves):
offline strip, maintenance strip and gate, phone-service strip, `ViewAsBanner` (3 arms: "Viewing as X" + "Exit and return to
the admin console"; "Opening as an operator"; failed read + "continue as a normal user"), `ClientAnnouncements` (one at a
time, dismiss needs `org:manage`; in view-as the press says "Only the account can dismiss this"), `TrialBanner` (last day,
under 10% of minutes, ended; "Close until tomorrow"), top bar (h1, Find, live calls, trial or credit item, Wide/Mobile, Help,
bell, Pip), `CreditStrip` (phone, every screen but the dashboard), `PhoneBar`, sidebar badge on Needs attention, `error.tsx`,
`loading.tsx`.

**Title.** The h1 is printed by the top bar (`[slug]/ClientTopHeader.tsx`, `lib/clientPageTitle.ts`), not the page. At 1440 px
with a trial it is cut: "Dashbo...", "Perfor...". The reference wants a big title IN the page. Plan: on a converted route the
page prints the h1 through one shared head (words still from `clientPageTitle`, one source) and the top bar stops printing
it. On campaigns the top bar keeps its h1. Pinned by `clientPageTitle`, `shellNavigation`, `helpAndShell`, `a11y` tests.

**Scope warning.** Popover, menu, drawer, dialog, toast, hover card and the tour can render outside the page's own DOM. A
`data-look` on the page's wrapper would leave them in the old palette. Put it on the shell root (or `<html>`), chosen by path.

**Result colours vs today.** `OUTCOME_DOT` (`[slug]/calls/callColumns.tsx:65`): goal reached green, interested ink blue,
call-back TEAL, handed over ochre, hung up early plum, said no orange, did not connect red, answered grey. The brief wants
booked/won green, interested blue, call back amber, missed/refused red, others grey. Decision: won green, interested blue,
call back amber, did not connect red, said no a lighter red, and the other three in three greys. Each kind keeps its OWN class
name, so `outcomeColours.test.ts:63` (no two kinds share a class) still passes; its 3:1 contrast half must hold for the new
values. Use new result tokens, not a re-pointed `--series-4`: the chart series tokens also paint 2nd/3rd/4th series.

---

## 1. `/c` (junction)

**File** `app/c/page.tsx`; `app/c/layout.tsx` is manifest metadata only. **Who**: any signed-in client person, from sign-in,
the site's "your console" link, the installed app's start page. Not in the shell: uses `AuthPageFrame`.

**Keep**
- Redirects by `location.replace`: first run due (owner, not view-as) -> `/agents/first`; go-live due -> `/go-live`; else the
  dashboard; 403 `forbidden` -> `/signup`. A failed first-run or go-live read falls through to the dashboard.
- Skeleton "Opening your console..." while reading AND while redirecting; `ClientSessionGate`.
- Failure: "We could not open your console", `AuthProblemNotice`, "Sign in again".
- `org_required`: "Choose an account", "Your login opens more than one.", list (name, Owner / Team member, link), "Only the
  first 50 are shown.", skeleton "Finding your accounts...", failure with retry.

**Wrong today**: account rows have no mark to tell them apart; plain cream card. **Change**: white panel on the cool canvas,
each row a deep green square initial (not an agent colour), role as a grey chip. **Shared**: `AuthPageFrame`, `Card` (auth
lane; Card is campaigns' too). **Tests**: `clientJunction`, `a11y`. **Risk** low. **Size** S. Convert with the auth screens.

---

## 2. `/c/[slug]` Dashboard

**Files** `[slug]/page.tsx` -> `DashboardScreen.tsx` and its siblings. **Reached**: sidebar "Dashboard", phone bar "Home",
`/c`, error screen exit, "Go to my dashboard" on Go live.

### Variants (what shows each)
| Variant | Condition | Difference |
|---|---|---|
| Owner never started first run | 0 agents, `org:manage`, not view-as, `firstRun.due`, 0 jobs | sent to `/agents/first`; only the skeleton paints (:125-128, :268) |
| Brand-new, started or put aside | 0 agents, `org:manage` | job cards first; Next steps open, led by "Meet your agent"; "No agent yet" chip; action "Meet your agent"; "Your agents" absent |
| Setting up (paid, go-live owed) | `goLiveOffered` | Next steps open and ABOVE the figures, "Go live: step n of 3" |
| No agent live | `anyLive === false` | job cards open as a block; once one is live, one folded row under the figures |
| Trial | `data.trial.on_trial` | trial panel; credit tile shows the trial line, not health; agents "On for test calls"; spend hint "free in trial (worth ...)"; no campaign action on a test-calls trial |
| Trial ended unpaid | wallet `trial.test_calls_only`, inactive | shell strip; the lead action is "Add credit"; no trial panel |
| Paying, all well | | figures lead, Next steps folded to one line |
| Credit low / stopped | `walletState` | a credit step; "stopped" opens Next steps by itself; tile red with a filled "Add credit" |
| Invoiced | `prepaid: false` | no credit tile, no credit action |
| Number held | `numbers[].held` | red notice with the release date |
| Staff | no `org:manage` / `billing:read` | no job cards, add-agent, credit or campaign action, spend, cost per lead, summary offer, hours button or setup X |
| View-as | `session.impersonateOrg` | no first-run redirect; controls follow `/v1/me`'s effective permissions; every link keeps the view-as marker through `href()` |

### Keep list
**Page states**: two skeletons until the dashboard, me, agents, first-run and the 4 notice reads (line incidents, profile,
forwarding, gaps) settle, so it arrives in ONE paint (:142-143, :268-282); whole-page `ProblemNotice` with retry when there is
no data, offline included (:294); a later failed poll keeps the figures under a notice (:342).
**Pip surface** (:160): about 20 facts (state, calling credit in words, calls, average length, leads, goal reached, after hours
and its basis, mood split, attention total, month charges, minutes, rows shown). Must stay declared before the early returns.

**Notices, in this order** (:346-362)
1. `LineNotice`: headline, what we did, "+n more lines", the whole strip links to `/settings/line-protection`; failed read:
   "Couldn't check your phone lines" + "Check lines".
2. `HeldNumberNotice` (`role=alert`): "Calls stopped. Add credit to keep your number(s).", release day or "Released soon.",
   "Nobody answers it, and no rent is charged.", "Once released, we can't get it back." (never behind a tap), Add credit.
   Failed read: "Couldn't check your numbers" + Try again.
3. `ExistingNumberPrompt`: "Keep the number your callers already know", info, Set it up, Not now (remembered on the device);
   only with a WHYB Voice number and no forwarded line.
4. `TrialCallPanel` (trial only, below).
5. `PipNotes`: Pip's own notes with tone, one button (opens a screen, or fills Pip's ask box), Dismiss where allowed, 2 shown +
   "Show n more / Show fewer", marked seen once, failed read + Try again, nothing while loading.

**Trial panel** (`TrialCallPanel.tsx`, `TestCallStatus.tsx`): title "Your free trial"; days-left chip (end time in its
tooltip); "x of y test calls today"; free-minutes meter, used-up hint or "No minute limit"; rule line; "How test calls work"
fold (end time, do-not-call, hours, AI truth); promise notice + Accept promise; blocked reason; form: agent select (drafts say
"gets ready when you call"), agents failed + Try again, no agent + Build your first agent; number; own-number tick; "Make a
test call" with its wait reasons (paused, on a call, agents loading, type a number, tick) and faces "Getting it ready" /
"Calling"; server refusal text; `LifecycleError`; calls-paused note; `ProblemNotice`; "Choose a Clear voice" on
`trial_studio_minutes_used`; the followed call ("This test call" / "Your last test call": state, sentence, number it rang from,
agent, placed, live clock or length, how it went, headline, Open this call); "Earlier today" (2 rows: agent, time, result,
length, Open); recent-calls failure; Edit agents; "Ready to go live?" + info + Add credit. Dynamic import stays
(`routeBundleSplit.test.ts`).

**Job cards** (`JobStartersCard.tsx`): "What should your agent do?", "Pick a job to start.", up to 6 (icon, title, line). With
no agent a press stores the pick and opens `/agents/first`; else it links to the set-up screen. Folded: "Give an agent a new
job" with `aria-expanded`.

**Next steps** (`NextSteps.tsx`): credit low/stopped (:220); first agent Start/Continue (:234); go live step n of 3 (:248);
business setup with its reason, "n of m steps left" and the X "Hide from dashboard" + toast (:278); attention count or failed
(:298/:308); missed calls today -> filtered log (:329); goal reached -> `/leads` (:345); unanswered questions -> the agent's
Training or Knowledge, with the agent's name, or failed (:382/:400); readiness failed (:415); up to 2 readiness fixes with the
agent's name (:429). Ranking; one row per problem; one top step; groups "Needs you now" / "Make your agents better"; readiness
meter (%, band word, `role=meter`, fixes left or "Nothing left to fix", info tip, own skeleton); "See all" only when the queue is
not empty; "All clear. Nothing needs you." only when all three reads answered; folded line "n things to do · n% ready" with
Show/Hide; soft entry of new rows; `data-step` keys (tests).

**Pinned charts** (`components/copilot/PinnedCards.tsx`): rename in place, up, down, remove with Undo, refused text, skeleton,
failure; nothing until one is pinned; read-only without `copilot:use`.

**This week** (`WeekRecap.tsx`): Calls (sparkline), Answer rate, New leads (the business's own word), Average call length; each
with its change vs the previous 7 days or "None in the previous 7 days"; skeleton, failure, stale-with-notice; quiet-week chips
(No calls this week, n calls last week, n new leads, No agent yet). Up to 3 actions from `recapActions` (credit, meet your
agent, add an agent, open/see agents, start/open campaigns, see calls), at most one filled.

**Your agents** (`AgentsAtAGlance.tsx`): name, direction words, last call time, "n calls so far", state from `liveState`,
chevron, whole row a link; skeleton, failure; hidden with no agents.

**Calls each day**: 7 India-time days, zero days kept, Completed / No answer / Failed / Still running (empty classes dropped),
hover readout, Show as table, empty text. **How calls ended**: ranked bars with counts, Show as table, empty text.
**Latest calls** (6): name or number, number beside a name, live dot, "Test call", one-line summary (full in the tooltip, italic
while pending), outcome mark + words, Needs you mark, follow-up mark, time, length, cost ("—" when null, absent for staff),
whole row a link, read-ahead, View all, skeleton, empty drawing + hint, failure, stale notice, arrival motion, 2-line phone row.
**Daily summary offer** (`org:manage`, while off): line, "Send me a daily summary", inline error, toast, read failure.
**Credit and spend**: credit (minutes left, rupees in account, health word, trial line, Add credit; loading, failure, stale);
spend this month (`billing:read`; minutes used of included, or trial worth; link); cost per lead / goal / answered call, 7 days
(count, spent, link, "None yet"); captured after hours (your hours / 9am-9pm, "Add your hours" for owners).
**How callers sounded**: donut, total rated, moods, table, empty.

### Wrong today
1. No page title in the page and no sentence that answers "how is it going"; the title is cut in the top bar.
2. Notices, job cards and the trial form all stand above the first figure ("This week" starts near 640 px in the picture).
3. One colour, one weight: agents have no colour, results are 6 px dots.
4. What needs the owner is folded to one line for a working account; the reference gives it the top right.
5. Two filled buttons can show at once (This week's and the top step's).

### What changes
```
Dashboard                                              [See calls] [Add an agent] [Start a campaign*]
38 calls today, 212 in the last 7 days. 12 people reached a goal. 2 calls on now.
[notices: line, held number, existing number, Pip's notes]          (white panel rows, tone chip at left)
[while setting up: job cards; Next steps open]                      [on trial: trial panel, white]
+- main (1fr) --------------------------------+  +- side (372px) -------------------------+
| This week: 4 figures in one panel           |  | Needs you (= Next steps, OPEN)          |
| Calls each day (chart)                      |  |   ready meter; rows: chip, text, button |
| How calls ended (bars)                      |  | Agents now (= Your agents)              |
| Latest calls (agent square + result chip)   |  |   square, name, job, n calls, chip      |
| Pinned charts                               |  | Credit and spend (4 rows)               |
| Give an agent a new job (folded row)        |  | Daily summary offer                     |
+---------------------------------------------+  | How callers sounded                     |
                                                 +-----------------------------------------+
Phone, one column: notices, figures, Needs you, agents, chart, calls, the rest.
```
- **Summary sentence**, all from reads already made: `calls_today`, `calls_7d`, `hot_leads_open` (in `goalReachedWords`), and the
  live count from `useCalls({status: "in_progress", limit: 20})`, the shell's own query key, so no extra request ("20+" when
  full). Quiet day: "No calls yet today. 212 in the last 7 days." The mock's "booked 9 appointments today" is NOT readable: no
  field holds it. `call_back_booked` is call-backs, for 7 days, and must not be passed off as appointments.
- **Main action**: `recapActions` moves to the head unchanged (one filled, up to 3; under the title on a phone). While setting up,
  the top step keeps the filled button and the head's are bordered; afterwards the head's is filled and the top step's bordered.
  Deliberately changes `dashboard.test.tsx:1497`.
- **Needs you** open by default in the side column; Hide/Show stays; a phone starts folded as today. This reverses the 5 Nov "fold"
  rule on wide screens because the reference shows it open; the figures still lead on the left. Title "Next steps" while setting
  up, "Needs you" after. Row chips: Stopped (red), Low credit (amber), Missed (red), Goal reached (green), Question (blue), To do
  and Fix (grey). The X, See all, the meter and the groups all stay.
- **Calls chart**: the API sends four call statuses per day, so: Completed deep green, No answer red, Failed darker red, Still
  running grey. Booked / Interested / Call back PER DAY **needs a new API field** (an outcome split on `DashboardDayOut`). Until
  then "How calls ended" below it carries the result colours for the week. Not needed to convert the screen.
- **Latest calls**: add the agent's square + name (`agent_name`, `agent_id`) and Incoming/Outgoing (`direction`): all already in the
  row data. The outcome becomes the result chip. Keep the two-line row, not the mock's 5-column table: summary, cost, marks
  and phone number would not fit it.
- **Agents now**: agent square; "On n calls" from the live list grouped by `agent_id`, else `liveState`'s own words, never
  shortened to the mock's Ready/Paused.
- Figures stay ink; only the change is coloured. Every block keeps its own loading and failure arm inside its panel.

**Shared with campaigns**: `Section`, `StatusPill`, `Metric`, `EmptyState`, `InfoTip`, `feedback`, `components/ui` (buttons, Card,
Skeleton, ProblemNotice, NoticeBox), `LiveDot`, `RowLink`, `Why`, and **`[slug]/TestCallStatus`** (the campaign test call draws
it). `PinnedCards` is on the admin home too. Not used by campaigns: BarChart, DonutChart, StatsBand, UsageMeter.
**Tests**: `dashboard` (about 80 cases, the main pin), `goLive`, `pipNotes`, `trialTestCalls`, `clientTrial`, `businessCapabilities`,
`businessProfile`, `billingAuditFixes`, `copilotCharts`, `paperworkResolver`, `waitUntilReadyClient`, `responsive` (LatestCalls),
`routeBundleSplit`, `sharedPiecesShortCopy`, `simpleCopy`, `helpAndShell`, `outcomeColours`, `charts`, `a11y`.
**Risk: HIGH** (12 variants, the one-paint rule, the first screen everyone sees). **Size L.**

---

## 3. `/c/[slug]/attention` Needs attention

**Files** `attention/page.tsx`, `rows.tsx`, `copilot.ts`. **Who** `leads:read` (owner, staff, view-as). **Reached**: sidebar (badge =
unseen problems), bell "Open everything that needs you", dashboard See all / Review all, desktop alerts.

**Keep**: "Most urgent first."; refusal "You need access to leads. Ask your owner."; kind filter with the server's counts (All +
each kind present, only with 2+ kinds, scrolls sideways, falls back to All when a kind empties); with one kind its label and count
as text; rows: kind word and tone, time, full title (may hold a phone number, never put in the link), detail, an action named
per kind or per cause ("Get a number", "Confirm the number"), whole row one link; no link and no action when `href` is null; an
unknown kind is still listed; 13 kinds in `KIND_COPY`; urgency order, then newest; "Showing newest n of m"; skeleton; failure with
retry and NO list; empty: drawing, "No problems right now.", hint, "See your next steps"; opening marks problems seen (needs
`leads:write`, never before the feed answers, silent on failure); Pip surface with the filter as a writable field.

**Wrong today**: 1) no title or count sentence in the page; 2) 13 kinds told apart by a 6 px dot; 3) an 896 px column on an empty
canvas; 4) calls nobody answers look no heavier than an upload not accepted.

**Change**: title; summary from `total` + `counts`: "7 things need you. 2 are calls not being answered." (second part only when
`inbound_stopped` > 0; "Nothing needs you right now." at 0), then "Most urgent first.". No head action: each row has its own.
One white panel: filter on top; rows = kind chip, title/detail, time, bordered button. Chips red: calls not being answered, call
failed, delivery failed, action needs a connection; amber: credit low, needs you, stalled, blocked, quiet number, memory paused,
data request; green: goal reached; grey: upload not accepted. Full width. No new reads.

**Shared**: PageHeader, SegmentedControl, EmptyState, buttons (all campaigns too). `KIND_COPY` is local. **Tests**: `attention`,
`businessWords`, `simpleCopy`, `clientVisibleText`, `routeModuleExports`, `shellCounters`, `a11y`. **Risk** low. **Size** S.

---

## 4. `/c/[slug]/improve` Improve

**Files** `improve/page.tsx`, `components/improve/account/*` (9 cards), shell `components/improve/ImproveCard.tsx`, `AskPipFix.tsx`. **Who**
`leads:read`. **Reached**: sidebar. One `GET /v1/improve`, plus weekly summaries and the questions read.

**Keep** (every card: title, hint, info tip where there, skeleton, failure with retry, its quiet line)
- Refusal "Your role cannot see how your campaigns are doing."; page line "What would make your results better, across all your
  campaigns and lines."
- **Your week**: week date, Pip's paragraph, Calls, Outgoing answered (x% of n), Goals reached, Fixes + tip; Past weeks / Hide past
  weeks (own read, "No earlier weeks yet."); "The first one comes the Monday after a week with calls."
- **Compare your campaigns**: best sentence; too close; too few (minimum named); table (Campaign or line, Answered, Stop early, Goal
  reached, Hang up in n s, Per goal; "—" = too few; best row tinted + "Best"; names link to that one's Improve; sideways scroll;
  caption); "What X does differently" (opening line, steps, hours); "Use what works on" select; one Pip button per difference
  (asking, asked, failed, refused; "Pip is writing it. Review it in Script"); "Change the calling hours on X"; "Its opening, steps
  and hours are like the others'..."; no-calls line.
- **Number health**: sentence (flagged / none dropped / too few, with both minimums); per number last week % · before %, or calls last
  week; sparkline; "May be labelled spam"; Open your phone numbers when flagged; none line.
- **Mistakes across campaigns**: label, "n calls on m campaigns and lines. Likely...", each agent's settings link, Company training;
  needs-two and none lines.
- **Questions no agent could answer**: 5 most asked, calls, agents, Teach an answer; What your agents know; none line.
- **Cost per result**: total per goal, or spent with no goal; days; ranked rows; "Only people who can see billing see what results
  cost."; nothing spent.
- **People waiting on you**: goal-reached count -> `/leads?status=hot`; call-backs -> `/callbacks`; none line.
- **Contact list health**: do-not-call, could not be reached, called too often (days); Review your campaigns; clean line.
- **Pip's fixes**: what, where, when, Versions or Calling hours link; none line.

**Wrong today**: 1) nine cards of equal weight; 2) no summary; 3) its numbers sit in small muted text; 4) "People waiting on you", the
urgent one, is seventh; 5) the best row's tint is the only colour.

**Change**: title; summary from the same read: "₹142 per goal in the last 30 days. Best: Site visits, 31% reach the goal." (cost part only
when `total_cost_per_goal_inr` is there; best part only with `best_id`; otherwise today's page line). No head action. Layout: left:
Your week, Compare; right 372 px: People waiting on you, Number health, Questions; below in two columns: Mistakes, Cost per
result, Contact lists, Pip's fixes. Nothing folded. Your week's figures at 17 px ink. Chips: Best green, spam amber.

**Shared with campaigns: `ImproveCard`** (`campaigns/CampaignBoosters.tsx` and 6 cards it draws; inbound lines too), `AskPipFix` (inside
the Diagnose cards), `StatusPill`, `ScrollRegion`. Restyle only through the scope, never by editing their classes.
**Tests**: `accountImprove`, `improveCards`, `a11y`. **Risk** medium (the shared card). **Size** M.

---

## 5. `/c/[slug]/performance` Performance

**Files** `performance/`: `PerformanceScreen`, `Filters`, `LastHour`, `Breakdowns`, `PerformanceCharts`, `QualityWeeks`, `ReplySpeed`, `copy`.
**Who** `calls:read`; spend only with `billing:read`. **Reached**: sidebar.

**Keep**
- Refusal; "How your agents did, <dates>."; "Updating...".
- Date range (default 30 days; at most 366, cut to the last 366; clear = default); "Include my test calls"; Agent; Campaign or line (two
  groups; archived ones hidden unless chosen); Which way; Clear filters; "We could not list your agents, lines and campaigns."
- **Last hour**, only while a call is live: "n on a call now", calls in the last hour, sparkline; polite live region; every 30 s.
- **Figures**: Calls, Answer rate, New leads, Interested rate, Average call length, Spent, each with its change or hint; skeleton; a
  failure keeps the old ones; "Spend is shown for the whole account, without filters."
- **How fast your agent answered**: "Last 4 weeks, not the dates above" + tip; usual wait, slow wait, answered, average call with hints
  ("Not measured", "Too few calls", "1 call in 10 waited longer"); per language with 2+; week table (6 columns, 2 fold away on
  narrow); empty; failure.
- **Activity over time**: draggable window over at least 90 days, opening on the range; table; empty; error + Try again.
- **Day by day, week by week**: Day/Week/Month; totals sentence; sortable table, newest first (Spent only when allowed); Download;
  spend notes + "See spend in Usage"; empty; failure.
- **Who was on the call**: Person/Outcome/Agent; "Only people with more than one call"; headline; sortable table (name -> lead or
  latest call, calls, answered, latest, how it went); Download (never for people); "Showing the n with the most calls."; test-call
  note; two empties; failure.
- **How calls went, week by week**: 5 columns, Download, "Questions to answer" button per agent, tip, empty, failure.
- "The two panels below count every call." when narrowed; **funnel** (Calls, Answered, Showed interest; incoming/outgoing line) and
  **How calls ended**: tips, tables, empties, failures.
- **When it gets busy**: Calls / New leads, tip, table, empty, error. **How long calls last**: by Agent / Outcome, typical length, most
  calls under, "n calls from other agents are not shown.", tip, table, empty, error.
- Pip surface: 3 writable fields (first day, last day, test calls) and the figures as facts.

**Wrong today**: 1) eleven blocks of equal weight in one column; 2) the filters take three rows (about 190 px) before a figure; 3) panels
that ignore the dates or filters sit among those that follow them; 4) how calls ended comes ninth; 5) the ruled-paper empty state
(red margin line) reads as a mistake on white.

**Change**: title; summary from `stats`: "1,204 calls, 78% answered, 96 new leads, 15 Nov - 14 Dec 2026." (today's sentence while loading or
failed). No main action is invented; Download stays with each table. One filter panel, one row at 1440. Then: figures; [Activity
8 | How calls ended 4]; [Funnel 5 | When it gets busy 7]; period table; who was on the call; how long calls last; last, the two
blocks that ignore the dates (reply speed, quality weeks) with their notes. The "count every call" note moves INTO both the funnel and
outcomes panels, reworded to "This counts every call." (copy test), since they no longer sit below it. "Last 4 weeks, not the dates
above" stays true. Colours: activity deep green, endings in result colours, heat map green scale, agents' rows with their square;
Ridgeline draws every row in `--series-1` today, so per-agent colour needs a small colour prop.

**Shared with campaigns**: `Section`, `SegmentedControl`, `arc/calendar`, **`BrushChart` + `chart-core`**, EmptyState, ToggleSwitch.
`DataTable` is not campaigns', but calls, leads and admin use it. **Tests**: `performance`, `analyticsWaveB`, `charts`, `simpleCopyLegal`,
`outcomeColours`, `a11y`. **Risk** medium (many charts; the logic is untouched). **Size** L.

---

## 6. `/c/[slug]/quality` Quality

**Files** `quality/QualityScreen.tsx`, `QualityReport.tsx`, `copy.ts`. **Who**: no check in the page; the server decides. **Reached**: sidebar.

**Keep**: "Practice calls we run on your agent. No real calls." + tip; the verdict in words (defect count, never a pass rate); month picker
with 2+ reports; skeleton; failure, with "This does not mean there are none."; "No quality report yet / It appears after our first test
run."; "We are fixing these. The report will be reissued."; "For the month ending..."; 3 figures (a percentage only when the basis
allows) and the basis note; "Since last month:" line; What we tested (trick-call count + tip, 3-column table, meaning folds under on a
phone); Known limits (none line, or intro + Why? + table); folds "What counts as a defect" and "What this report does not tell you", text
verbatim; Pip surface with the month writable.

**Wrong today**: 1) the verdict, the point of the page, is a small dot and words; 2) one failed read shows two notices and two retries;
3) narrow column, ruled tables on an empty canvas.

**Change**: title + verdict chip (green / red); summary = the verdict sentence ("No defects found across 48 practice calls."), then the
description with its tip. Month picker top right. Panels: figures with the month/basis/trend lines; What we tested; Known limits; the two
folds. One failure notice with both sentences and one retry.

**Shared**: Metric, Section, SegmentedControl, InfoTip, EmptyState, `Disclosure` in `ui.tsx` (campaigns too); DataTable. **Tests**: `quality`,
`simpleCopyLegal`, `a11y`. **Risk** low. **Size** S.

---

## 7. `/c/[slug]/usage`, `/spend`, `/setup`, `/setup/existing-number`

Server redirects; nothing is painted. Usage and spend -> `/billing?tab=usage`; setup -> `/settings/business?mode=steps`; existing-number ->
`/phone-number/existing-number`. **Keep**: the files themselves (old links) and every query parameter they carry (a setup `step`, the view-as
marker). **Change**: none; the screens they land on are other lanes'. `[slug]/SetupChecklist.tsx` sits in this folder but Business
profile draws it. **Tests**: `consoleRouteRedirects`, `topup`, `adminInvoice`. **Risk** none.

---

## 8. `/c/[slug]/go-live` Go live

**Files** `go-live/GoLiveGuide.tsx`, `agents/first/shell.tsx` (StepRail, StepScreen), `inbound/PutLineLive.tsx`. **Who**: `org:manage`; others
see a `RestrictionNote`. **Reached**: `/c` after the first payment, the dashboard's step, the first run's result. Not in the sidebar.

**Keep**: "Go live", "3 steps to real calls" (wide only), "Skip for now" (leaves whatever the answer; a failure is toasted); rail with done /
here / next, finished steps clickable, phone "Step n of 3"; the server decides the step, moves on by itself, and leaves an owner who
went Back; skeleton "Checking where you are..."; failure.
- **Verify**: 5 headings (to do, in review, needs attention, agreements, done), hint, "Why?" where there is one; rows Business check /
  Agreements / No-cold-calls pledge with state and button (See what you sent, Read and accept, Accept the pledge); no primary in review.
- **Number**: 6 states (locked + Verify business first, add credit, ask, send certificate, being got, done); Back.
- **Put it live**: "Your number answers with": draft lines (Put it live / Write what it says / Open the line, errors); agent switches (name
  link, Taking calls / Off..., Switch on, the server's refusal as worded); number on no line + Add it to a line; no agent + Make an
  agent; line and agent skeletons and failures; "You're live" + "Go to my dashboard" and its error.
- Focus moves to the step's heading; Enter is the primary action; on a phone the action bar is pinned at the bottom.

**Wrong today**: 1) two h1 "Go live" (top bar, and :121); 2) a small column in an empty canvas; 3) the current step wears the ledger's
vermilion (`accent-stamp`); 4) row states are grey sentences.

**Change**: one page head: "Go live", summary "Step 2 of 3: get your number." from `guide.current`, Skip top right (bordered). One white panel
with rail + step. Row states as chips (green done, amber being checked, grey to do). Current step deep green on green soft. Agent squares
on switch rows. The step's primary stays the one filled button; "Switch on" may stay filled because that step has no primary until live.

**Shared**: StepRail / StepScreen with Meet your agent and New agent (agents lane), not campaigns; PutLineLive with a newly bought number;
`Why` and ActionButton with campaigns. **Tests**: `goLive`, `simpleCopy`, `clientPageTitle`, `a11y`. **Risk** medium. **Size** M.

---

## 9. `/c/[slug]/help` and `/help/[topic]`

**Files** `help/page.tsx`, `help/[topic]/page.tsx`, `lib/helpPages.ts`. **Who**: everyone. **Reached**: the Help menu (from `sm`), a row in the
sidebar menu (phones), links.

**Keep**: "Short answers. Pip answers anything else."; "Show me around" (4-step tour); "Talk to us on WhatsApp" (new tab), "Call us" and "We
answer <hours>." only when the support contact is set; eight topics (title, line). Topic page: back link, title, line, "Updated <date>",
numbered points, the one button to its screen. Unknown topic: "That page is not here", back link.

**Wrong today**: 1) a 672 px list alone on the canvas; 2) a topic's title is a small h2 under a generic h1; 3) the way to a person looks like
any other button.

**Change**: title, description as summary, actions top right: Show me around and Call us bordered, WhatsApp filled when there is a contact.
Topics in one white panel, two columns on wide. Topic page: its own title is the big title, points in a panel at reading width, the
next-screen button filled.

**Shared**: PageHeader, NoticeBox (campaigns too); `TourLayer` with the agent tour (drawn over the page: see the scope warning). **Tests**:
`helpAndShell`, `clientPageTitle`, `a11y`. **Risk** low. **Size** S.

---

## Order I would convert in
1. **Quality**: small; proves the head, panels, figures, table and chip.
2. **Needs attention**: proves the chip + text + button row that the dashboard's "Needs you" reuses.
3. **Help** (both pages): proves the head with actions.
4. **Dashboard**, in five steps: head and summary; panels; side column; agent squares and result chips; trial panel. Once its two patterns
   exist, do it before the bigger pages, because it is what the founder looks at first.
5. **Improve**: after the scope is proven, because its card is also the campaigns' card.
6. **Performance**: the largest; reuses the dashboard's charts and colours.
7. **Go live**: together with Meet your agent (agents lane), one change to the rail. 8. **`/c`** with the auth screens. Redirects: nothing.

## Missing from the shared kit
- Page head: h1 (words from `clientPageTitle`), one summary sentence, actions; with the top bar's h1 off on converted routes.
- The scope at shell level: tokens, 12 px corners, the white panel around `Section`, `StatusPill` as a chip, and `.ledger-surface` made plain (it
  draws ruled paper inside `EmptyState` and framed steps).
- `ResultChip` and result tokens: one table for chip, dot and chart fill.
- `AgentMark`: speech-corner square + initial, colour picked from `agent.id` (survives a rename), always beside the name, first letter taken by
  whole character (Telugu, Hindi). White on the mock's green #1fae63 is 2.88:1 and on its orange #e2702c 3.19:1, both under 4.5:1 for small
  letters. Use about #14803f and #b94f14 (5.01:1 each); the purple #6b46d6 passes (6.05:1).
- Action row: chip, title, line, button; stacks on a phone.
- A fill per series for stacked `BarChart` (it only takes fills per category for one series); a colour per row for `Ridgeline`.
- `contrast`, `contrastTokens` and `noticeStyle` tests know one palette and must read the scoped one too. The mock's group label grey #7b8b83 is
  3.58:1 on white: too light for text.
- The scope must also win over the dark-mode block, as the brief says light only.

## Question for the founder
1. The mock's logo says "WHYB Voice"; the product says WHYB Voice everywhere, the Help title included. I keep WHYB Voice unless told otherwise.

Decided without asking: Needs you open on wide screens; the day chart keeps call statuses until a per-day result field exists; the summary
does not claim "booked appointments".

## Bugs seen (not fixed)
- Two h1 on Go live (`GoLiveGuide.tsx:121` and the top bar).
- Page title cut at 1440 px with a trial and live calls in the bar.
- "Agents didn't load. Reload the page." stands beside a "Try again" button (`TRIAL.agentsFailed`).
- `LastHour` draws nothing when its read FAILS, which reads as nobody on a call; the filters' failed lists have words but no retry.
- Quality: two failure notices and two retries for one failed read.
- "Updating..." on Performance watches only the figures and the funnel, not the tables or the other charts.
- Improve, Go live and Help declare no Pip surface, though `REDESIGN-2.md` says every screen does.
- Improve's Compare column "Answered" holds a share, while the sentence above it uses "answered" as a count.
- `LatestCalls` keeps a `headingLevel` prop for an agent page that no longer draws it.
