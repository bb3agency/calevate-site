# Lane `shared`: tokens, shells, shared kit, the opt-in look, agent colours

Read from source at `ui/colour` e9419a8b7. Counts are static JSX/constant uses in `apps/web/src`, split client / admin / campaigns
(campaigns = `/c/[slug]/campaigns/**` plus admin `campaigns` and `campaign-setup`). Contrast figures are WCAG 2.x, computed.
No build and no browser was run. Anything marked CHECK must be looked at in a browser.

## 0. Decisions in one place
1. One hidden marker element, `data-look="whyb"`, rendered by React from the pathname. CSS reads it with `:root:has(...)`, so dialogs, toasts, menus and Pip (portals into `document.body`) get the look too. No effect, no flash, nothing to clean up.
2. The whole window follows the route. On a campaigns route the menu, bar and dialogs are today's. Menu ITEMS and their order are the same in both looks, so only colours change when a person enters Campaigns.
3. New values live in their own file, `src/app/look.css`. `:root` in `globals.css` keeps the khata values, so campaigns, marketing, print and emails do not move.
4. The canvas arrives through one new token, `--page`. Panels are opt-in per section (`<Section panel>`), never automatic: 82 files pair `Section` with their own list or frame and would get boxes in boxes.
5. The page title moves from the top bar into the page; the shell still prints the one `h1`.
6. Agent colour is a fixed slot worked out from the agent id: 8 solid, then 8 outlined. No new API read.

## 1. The opt-in mechanism
### 1.1 Where the attribute is set
`src/lib/look.ts` (pure, testable):
```ts
export type Look = "whyb";
/** Screens converted so far. `exact` = this page only, not the pages under it. */
const CONVERTED: readonly { path: string; exact?: boolean }[] = []; // "/c/*", "/c/*/calls", "/admin/tenants/*/agents"
/** Never converted (founder, 14 Dec 2026). Wins over CONVERTED. */
const LEFT_ALONE = ["/c/*/campaigns", "/admin/tenants/*/campaigns"];
export function lookFor(pathname: string | null): Look | undefined
export function useLook(): Look | undefined // lookFor(usePathname())
```
Match segment by segment (`*` = one segment), longest entry wins, LEFT_ALONE first. Not `includes("/campaigns")`: `/jobs/campaigns` is a public page and a slug may be any word.
`src/components/lookMarker.tsx`: `<span hidden data-look={useLook()} />`. React omits the attribute when the value is undefined.

Mount it once per realm, OUTSIDE the session gates and before `data-app-shell`:
- `src/app/c/[slug]/layout.tsx`, inside `<Providers>`; `src/app/c/page.tsx` (account chooser, no shell).
- `src/app/admin/layout.tsx`, above `AdminSessionGate`. The gate's skeleton, `AdminMfaGate`, `StepUpPrompt` and the idle dialog render outside the shell div, so an attribute on the shell would miss them.
- `(auth)/auth/layout.tsx`, `signup/layout.tsx`, `oauth/callback` when those convert.

Not on `data-app-shell` itself, for the reason above; the marker also leaves that element untouched for campaigns.

Why this way: `usePathname` works in server rendering (every page is `force-dynamic`), so the first HTML already carries it. On client navigation it changes in the same commit as the new page and its `loading.tsx`, so there is no mixed frame.
Rejected: an effect writing `document.documentElement.dataset` (flash on first paint, leaks if a route forgets); an attribute on `<main>` only (portals stay cream); passing classes through a provider (hundreds of call sites). `:root:has()` is already relied on here (`html:has([data-app-shell])`).

### 1.2 The CSS
`globals.css` gets `@import "./look.css";` directly under the tailwind import. `:root:has([data-look="whyb"])` is specificity (0,2,0), so it beats `:root` wherever it sits. It must stay a SEPARATE file: `contrast.test.ts` takes the last assignment in `globals.css`, `contrastTokens.test.ts` the first after a marker, and `brand_tokens_test.py` and `outcomeColours.test.ts` slice blocks.

Colour utilities already follow a scoped override: `@theme inline` compiles `bg-brand` to `var(--brand)`, opacity forms included. These theme values are literals today, compiled into the utility, so they CANNOT be overridden until they go through a variable (same computed value for campaigns):

| theme key | now | becomes | khata value in `:root` |
|---|---|---|---|
| `--radius-card` | `14px` | `var(--card-radius)` | 14px |
| `--text-title` + line-height, letter-spacing | literals | `var(--type-title)` ... | as now |
| `--text-heading`, `--text-body`, `--text-meta`, `--text-figure` + line-heights | literals | `var(--type-*)` | as now |

Tailwind's own `rounded-md`, `rounded-lg`, `text-sm` compile to `var(--radius-md)` etc., so the look can set those directly. CHECK the built CSS once for all of them.

Other new tokens, khata value as default:
- `--page: var(--surface)`; `SHELL_MAIN_CLASS` (`ui.tsx:1440`) swaps `bg-surface` for `bg-(--page)`.
- `--edge-shadow` for the two `rgb(64 46 20 / 0.12)` literals in `scroll-shadow-x` (`globals.css:949,951`).
- `--ledger-margin: var(--accent-stamp-line)` for `ledger-surface`.
- `--page`, `--ledger-margin` and the existing `--ledger-rule` hold a `var()` that is resolved at `:root`; the look must redeclare them, they do not follow by themselves.

Component rules also go in `look.css`, keyed on `data-slot` / `data-pill` hooks and always prefixed `:root:has([data-look="whyb"])`. For a rare one-off class: `@custom-variant whyb (:root:has([data-look="whyb"]) &);`. Markup differences use `useLook()` in client components. One look per window, no nesting.

### 1.3 Edge cases
| Case | What happens |
|---|---|
| Dialogs, drawers, menus, popovers, tooltips, toasts, step-up, Find palette, Pip | All are portals (`modalDialog`, `drawer`, `toast`, `stepUpPrompt`, `command-palette`, `CopilotDock`, `MobilePreview`, Radix `popover`/`menu`/`hover-card`/`tooltip`). Covered, because the tokens sit on `:root` |
| A toast or Pip open while moving between a campaign and another screen | It recolours with the window. Correct |
| Campaign flow full screen (`CampaignFlow.tsx:585`) | Stays khata: the route carries no marker |
| Mobile preview | An iframe of the same URL: its own document and marker. The frame around it follows the parent |
| Print (`lib/printDocument.ts`: invoice, receipt, statement, caller notice) | Copies stylesheets and html classes into a blank frame, no marker, so paper prints exactly as today. Do not copy the marker. On screen the documents use fixed white and slate and do not change |
| Admin UI kit page (`admin/ops/kit/sections/callFlow.tsx`) | Imports campaign pieces; once that page converts they show in the new look there. It is a kit page, not campaigns. Accepted |
| Campaign pieces borrowed elsewhere | `callbackDialogs`, `followUpActions`, `CallbacksScreen`, `Inbound*`, `MakeCallScreen`, `HowTheySpeak`, `TrialCallPanel`, `JobAlertsList`, `LeadDetailsView`, `agentJobsList`, `AgentLifecycle`, `CreatedPanel` refer to `campaigns/`. They take the new TOKENS on their own routes; never edit a campaign file to restyle them |
| `UpdateWatcher` note | Already `var(--app, ...)`; follows |
| `viewport.themeColor` (`app/layout.tsx`) | `#fafafa`, neither palette. Set `#ffffff` per realm layout at the end |

### 1.4 Release order
Work screen by screen on the branch, but do not deploy a half-converted CLIENT console: the menu would flip cream and white on every click. Ship it when every client route except campaigns is converted, then admin. `CONVERTED` then goes away and only `LEFT_ALONE` remains.
Campaigns staying cream inside a white console will be visible to the founder. Making only the menu and bar white there later is a small change (give the shell its own look value). Default: leave.

## 2. Final token table (`look.css`)
| token | khata | whyb | contrast / note |
|---|---|---|---|
| `--app` | #f9f3e4 | **#f3f7f4** | canvas |
| `--page` (new) | = surface | **#f3f7f4** | the shells' `<main>` |
| `--surface` | #fffcf4 | **#ffffff** | menu, panels, dialogs |
| `--surface-muted` | #f4ecd9 | **#eaf1ec** | wells |
| `--line` | #e6dbc2 | **#dfe8e2** | hairline, decorative (1.25 on white) |
| `--text` | #1e2b3c | **#10201a** | 16.89 white / 15.62 canvas / 14.71 well |
| `--text-muted` | #4d4a45 | **#4a5b53** | 7.21 / 6.67 / 6.28 |
| `--text-faint` | #655f56 | **#5d6e66** | 5.40 / 5.00 / 4.71; 1.33 from muted (test floor 1.2) |
| `--action` | #1e2b3c | **#00603b** | white label 7.67 |
| `--action-hover` | #121c2a | **#004a2d** | white label 10.41 |
| `--on-action` | #fffcf4 | **#ffffff** | |
| `--brand` | #1f8a4c | **#17904f** | 4.09 white / 3.78 canvas; fills, focus ring (needs 3) |
| `--brand-strong` | #14683a | **#00603b** | 7.67 / 7.10 / 6.68; 6.70 on soft |
| `--brand-deep` | #0f5530 | **#004a2d** | 10.41 |
| `--brand-bright` | #2fb36a | **#1fae63** | 2.88: live dot beside words only |
| `--brand-soft` | #e5f1e0 | **#def5e7** | selected row, chips |
| `--success` / soft / line | #17643a / #e7f2e2 / #bcdcbf | **#0b6b3f / #def5e7 / #b5e3c8** | 6.58 white, 5.74 on soft |
| `--info` / soft / line | #1f4f8f / #e9eff6 / #c3d3e8 | **#1f4fb0 / #e1ecff / #bcd2fb** | 7.49, 6.29 |
| `--warn` / soft / line | #86500a / #fbf0d4 / #ecd59c | **#8a5300 / #fff0cf / #f2d795** | 6.33, 5.61 |
| `--danger` / soft / line | #a81e32 / #fbe9e6 / #f0c3bd | **#b3261e / #ffe3e0 / #f6bfb9** | 6.54, 5.39 |
| `--accent-stamp` / soft / line | #b5401b / #fbe8de / #e9b9a4 | **#5b38b8 / #ece5ff / #cfc0f7** | 7.77, 6.37. "The step you are on", "new". The old orange-red would read as "refused" beside the new red |
| `--chart-warn` | #e0a526 | **#f0a92e** | 2.02, exempt as today: legend, words and a table beside it |
| `--chart-danger` | #d64a3e | **#d64a3e** | 4.28 |
| `--chart-neutral` | #d5cab2 | **#c9d5cd** | exempt as today |
| `--series-1..6` | ledger set | **#17904f #3b74e0 #d4601c #1b8a99 #a87a12 #6b46d6** | 4.09 4.41 3.83 4.08 3.85 6.05 on white; 3.54 or more on canvas |
| `--result-good` (new) | none | **#1fae63** | 2.88: large bar fill only, as in the picture |
| `--card-radius` (new) | 14px | **12px** | |
| `--radius-md` | 6px | **8px** | buttons, fields |
| title | 22/28, -0.01em | **27/32, -0.02em** (phone 22/28) | weight 600 |
| heading | 17/24 | 17/24 | weight 600 |
| body and `text-sm` | 14/22, 14/20 | **15/22** both | CHECK admin tables at 1280. 203 `text-[NNpx]` literals remain (25 in campaigns); each screen lane moves its own to a role |
| meta | 13/20 | 13.5/20 | |
| `--elevation-1` | sepia | **none** | resting things have no shadow |
| `--elevation-2`, `-3` | sepia | same geometry, `rgb(16 32 26 / a)` | overlays only |
| `--edge-shadow` (new) | sepia .12 | `rgb(16 32 26 / .12)` | |
| `--ledger-rule`, `--ledger-margin` | rules | **transparent** | empty states become plain white panels |

Checked besides: muted on brand-soft 6.29, on #eef2ef 6.38; `live-sheen` peak #b2dfc6: muted 4.90, strong 5.21; shimmer band on warn-soft 6.80; disabled label on white 4.61 (4.28 on canvas; disabled text is exempt).
Changed from the picture because it fails AA: grey group labels #7b8b83 (3.58 on white) become `--text-faint`; a white letter on #1fae63 (2.88) and #e2702c (3.19) gets darker agent fills (section 5).

### Result colours, the same everywhere
New `components/console/resultChip.tsx`: `<ResultChip result="good|info|wait|bad|other">word</ResultChip>`, and `RESULT_FILL` for bars and legends.

| result | covers (`OutcomeKind`, lead stage) | chip text / ground | bar |
|---|---|---|---|
| good | hot (goal reached), booked, won | success / soft | #1fae63 |
| info | interested | info / soft | #3b74e0 |
| wait | call_back, due | warn / soft | #f0a92e |
| bad | not_connected, missed, said_no, lost, failed | danger / soft | #d64a3e |
| other | neutral, transferred, hung_up_early, contacted, new | muted / #eef2ef | #c9d5cd |

`OUTCOME_DOT` / `OUTCOME_ROW` (`calls/callColumns.tsx:65,81`) give eight kinds eight colours, a founder ruling of 27 Oct that `outcomeColours.test.ts` pins. His 14 Dec rule ("others grey") replaces it. Campaigns does not import them, so the calls lane may change them and the distinctness test together; the WORD must then always be printed beside the colour, or a distinction is lost. `LEAD_STAGE_DOT` (`ui.tsx`, `stateDots.test.tsx`) is the same question for the leads lane.

## 3. Shells
### 3.1 Client menu (`ClientSidebar.tsx`, `sidebarCollapse.tsx`, `navDrawer.tsx`, `lib/clientNav.ts`)
**Keep list:** every destination in `clientNavigation()` and its groups (no heading, Calling, Results, Knowledge, Rules & records, Account, footer Pip); lead words per business type; badges (attention = unseen; agreements outstanding; "99+"; none while unread or failed); badge dot on the collapsed rail; up to 5 agents listed under Agents, hidden when collapsed; folding groups (the open page's group cannot fold); trial menu (short list, "Your agent" to `/agents/first` while the first run is due, "Show everything / less", remembered per browser); `aria-current`; account-tour attributes; view-as parameter in every link; `title` on the collapsed rail; footer: business name and seat, business switch, "Account not read" failure, Help (phone only), Your account, Sign out, build stamp; collapse toggle; drawer close, scrim, focus trap, `inert`, safe areas.

**Today:** cream, cream border, selected row = 7% ink wash, an icon on every row, 255px.
**New, through `useLook()`:** white; `SELECTED_ROW` becomes `bg-brand-soft text-brand-strong font-semibold`, `SELECTED_ICON` `text-brand-strong`. Badges: soft ground with tone ink instead of solid; attention uses the danger pair, as in the picture. Agent rows keep their place UNDER Agents, with the 26px square before the name and no left rule. Not a separate "Agents" group as drawn: that would move every item when a person enters Campaigns, and there is no list when there are more than 5 agents.
**Keep the icons**, although the picture has none: the collapsed rail is icons only. **Keep 255px** (picture: 232): the rail geometry and the drawer tests depend on it.
**Collapsed rail:** 72px, unchanged.

### 3.2 Client top bar (`ClientTopHeader.tsx`)
**Keep list:** menu button (under lg); page title; Find (Ctrl/Cmd+K); Live pill (count, rupees a minute with `billing:read`, opens the one call or the filtered log, "couldn't check"); Trial chip with its panel (end, test calls, free minutes, Add credit) or "Trial ended"; Credit chip (low, stopped, minutes left while live); Wide/Mobile switch (lg up); Help (sm up); bell (unread count, error dot, retry, marked seen on close, shortfall line, see all); Ask Pip; `CreditStrip` on phones; desktop alerts hook.

**Why the title is cut:** the right group is `shrink-0` and takes about 1,015px with live calls and a trial; the title group is `min-w-0` with `line-clamp-1`. At 1440 the rail has 1,121px, so the title gets about 90px ("Campa..."). At 1024 the rail has 705px, so the right group itself should overflow (computed, CHECK).
**New:** bar 56px, white, hairline kept. Left: Find. Right: live, trial, credit (plain text, `BAR_STATUS` unchanged), switch, help, bell, Ask Pip. No title. To fit 705px: under `xl`, Find is icon-only and Wide/Mobile shows icons with `aria-label`s; the rupee rate is printed from `2xl` up and, below it, as a second line in the pill's tooltip and its accessible name. On campaigns the bar is exactly as now, cut title included (leave-alone rule).

### 3.3 Page top (new, replaces the bar title)
`components/console/pageTop.tsx`. The SHELL renders, at the top of the rail inside `<main>`, the `h1` (`clientPageTitle`, as today), one summary line and an actions slot. A page fills them with `<PageTop title? summary? actions? />`: summary and actions portal into the slots, a string `title` (agent name, caller) goes through context.
Why the shell keeps the `h1`: screens have many early returns (skeleton, refused, not found, offline) and each would otherwise lose its title. About 35 files state "No `<h1>`: the shell prints it". Screens with their own (`MeetYourAgent:299`, `GoLiveGuide:121`, admin `TenantShell:104,127`) keep exactly one by passing `title` or by switching the shell's off.
Rules: ONE summary sentence, numbers only from data the screen already reads, nothing until loaded (reserve the line, so no jump). One primary action. On a phone: title, summary, then actions at full width. `PageHeader` (44 client / 54 admin / 10 campaigns) stays for campaigns and for records under a page; a converted screen moves its description and main action into `PageTop`.

### 3.4 Strips above the bar
Order today: Offline, Maintenance, PhoneService, ViewAs, Announcement, Trial; then the bar; `CreditStrip` under it on phones. All keep place, words, roles and dismiss rules. `SITE_STRIP` and `AnnouncementBar` are white with a dot: tokens are enough. The view-as band stays a solid amber fill (white on #8a5300 is 6.33): "whose account is this" must stay loud.

### 3.5 Phone
Drawer as 3.1. `PhoneBar` (Home, Leads, Calls, Pip, More): active tab goes from ink to `text-brand-strong`; structure unchanged.

### 3.6 `ClientShellFallback`, `routeLoading.tsx`, the `loading.tsx` files
The fallback draws its own copy of the menu and bar: it must use the same `useLook()` classes and the page top, or the title jumps when the session resolves. `RouteLoading` shapes "page" and "detail" draw a title bar of their own; drop it under the new look.

### 3.7 Admin shell (`admin/layout.tsx`)
**Keep list:** menu with per-permission refusal sentence or dead label; "Operator console"; admin realm identity block; sign out; build stamp; command palette; "Waiting on us" bell (holds, line requests, identity checks, partial failure); breadcrumb on client pages; offline strip; MFA gate; step-up; idle warning; floating Pip.
The selected row is already green-soft, so tokens do most of it. Same page top. On `/admin/tenants/*` the bar keeps the crumb and `TenantShell` keeps its `h1`, section tabs and credit line. Keep the slate Pip button (`copilot.test.tsx:2346`) and the bordered identity block: once the client's selected row is green too, these and the subtitle are what tells the two consoles apart (`shellNavigation.test.tsx:447`).
Pressing a client's Campaigns tab flips the window to cream. `campaign-setup` is a Compliance page in its own right, not that tab: convert it, last.

## 4. Shared components
Each is safe for campaigns as long as edits are token indirections, `data-*` hooks or `useLook()` branches.

| Piece (file) | uses client/admin/campaigns | Today | New look, and how | Pinned by |
|---|---|---|---|---|
| `Section` (console/section) | 109/121/**7** | heading + content, no box | new prop `panel`: white, line, 12px, `px-5 py-[18px]`, heading 17/600, rows on hairlines without outer rules. Ignored unless the look is on | consoleFoundation, kit/* |
| `Card` (ui) | 11/4/**1** | box, rule under the title | tokens + `data-slot="card"`: header rule off, 18/20px padding. New work uses `Section panel` | responsive (p-4 sm:p-6) |
| `StatusPill` (console/statusPill, Shell) | 62/91/**14** | dot + word, no capsule (D-771) | add `data-pill`, `data-pill-dot`; look.css: soft ground, tone ink, 600, radius 7px, padding 2px 9px, dot hidden unless the caller passed its own `dot`. Reverses D-771 in this look: log it. Never in the top bar | liveAnimation, phoneService, stateDots |
| `StatusBadge` | 1/1/**1** | same | same rule | wireLookup |
| `PRIMARY_BUTTON` + sizes | 115/60/**20** | navy | tokens; `bg-action` class stays, tests read it | dashboard, agentDetail, agentTestSection, callReview, copilot, responsive |
| `SECONDARY_BUTTON` + SM | 362/155/**83** | hairline, regular weight | tokens; weight 600 by a look rule on a `data-slot` hook in `ActionButton`; bare uses per screen | responsive, phoneSweepW9 |
| `TEXT_ACTION`, `DANGER_BUTTON`, `QUIET_ICON_BUTTON` | 181/95/**38** | green text, crimson, grey | tokens | responsive |
| `ActionButton` (arc/feedback) | 209/197/**38** | wraps the above | hook only | kit/feedback |
| `FIELD*`, `Field`, `SearchField`, `ToggleSwitch` | 541/576/**94** | white box, 6px | tokens (8px radius) | responsive, phoneSweepW9, kit/inputs |
| `SegmentedControl` | 21/17/**7** | grey well, white thumb with a faint shadow | tokens | consoleComponents |
| `Tabs` (interior) | 2/0/**1** | `brand-strong` underline, or filled chips with `accent` | tokens | - |
| `SettingsLayout`, `SettingRow` | 32/45/0 | side list with 6% ink selected; label and value rows | selected becomes brand-soft, phone pill `bg-ink` becomes `bg-action`, both through `useLook()`; rows inside panels | - |
| `FilterChip`, `ChipGroup`, `FilterToolbar`, `PeriodToggle` | 12/14/**3** | pill, ink border when on | on = brand-soft + brand-strong through `useLook()` | kit/inputs |
| `DataTable` | 20/28/0 | bare on the page; sticky cells and head `bg-surface` | must sit in a panel: those grounds and the `scroll-shadow-x` covers are `--surface` and would show as white bands on the canvas. No campaign use, free to restyle | consoleComponents, kit/structure, liveAnimation, responsive |
| `HAIRLINE_LIST` and hand-written `border-y border-line` lists | 143 files, **16 campaign uses** | rules above and below | inside a panel, drop the outer rules. Per screen | - |
| `ScrollRegion` | 7/10/**1** | edge shadow | `--edge-shadow` | responsive |
| `NoticeBox`, `ProblemNotice` (`data-notice`) | 465/425/**59** | 2px rule on white, ink text | on the canvas a bare white strip looks broken: look rule on `[data-notice]` outside a panel = panel frame and padding, tone rule kept; inside a panel as today. No tinted card (11 Oct ruling stands) | noticeStyle |
| `EmptyState` | 50/65/**7** | ruled paper | ledger tokens transparent: plain panel | consoleComponents |
| `Skeleton`, `RouteLoading` | 183/139/**26** | 6% ink bars | tokens; on converted screens drawn inside the panel outline | - |
| `Metric`, `MetricRow`, `StatsBand`, `StatTile` | 31/78/**7** | label, figure, hairline under the row | the row sits in ONE panel with vertical hairlines, not four boxes | statTile, clientHealth |
| `Disclosure`, `Accordion`, `DISCLOSURE_LIST` | 46/13/**2** | box, 14px | tokens | consoleFoundation |
| `ChoiceCards`, `RadioGroup` | 11/13/**3** | green ring when on | tokens | consoleComponents |
| `Checklist`, `StepFlow`, `WizardSteps` | 7/6/**1** | green ticks, stamp for "here" | tokens ("here" becomes violet) | consoleComponents, firstAgent |
| `ModalDialog`, `ConfirmDialog`, `TypedConfirmation`, `Drawer` | 60/75/**13** | white, sepia shadow | tokens, nothing else | responsive, zIndex |
| `Popover`, `Menu`, `RowMenu`, `Tooltip`, toasts | 18/15/**2** | 10px, hairline, shadow | tokens | kit/*, zIndex |
| Charts (arc; `chart-core` `SERIES`) | 9/13/**1** | `--series-*` | tokens. Outcome charts pass `RESULT_FILL` by kind, never by position; square 11px legend marks, 2px gaps, 3px corners. Keep the data table | kit/charts |
| `UsageMeter`, `ProgressBar` | 11/7/**1** | brand fill | tokens | kit/charts |
| `Avatar` (business, person) | 1/0/0 | round, green-soft initials | stays round: round = person or business, speech corner = agent | - |
| Pip dock and panel | every page | white panel, hairline | tokens; launchers as today | copilot, planCard |
| `AgentMark` (new) | about 80 files name an agent | none | section 5 | new |

**Font finding.** Nilo is loaded at 200, 400 and 600 only (`app/layout.tsx`). By CSS font matching 500 falls to 400, so all 793 `font-medium` (75 in campaigns) should render as Regular. The picture's weight is 600: chips, buttons and row names must say `font-semibold`. Do not add a 500 face; it would change campaigns.

**Raw colours outside tokens** (console only, marketing excluded).
- Fixed on purpose: `invoiceDocument`, `receiptDocument`, `noticeDocument`, `documentParts` (slate and white paper), the Google mark, the opengraph image, the slate Pip button in `CopilotDock`, `lib/legal/document` (amber, public pages).
- To tokenise: `#16a05d` in `lib/copilot/highlight.ts`; `#5686FF` in `successRipple`; `#0F6B3D` in `razorpayCheckout` (payment window theme, set by hand); `#fafafa` in `layout` and `global-error`; warm `rgba(28,25,23)` shadows in `LeadDesk:207` and several `interior/*` files.
- `text-white` sits on token fills and is fine. `dark:` classes never apply (that covers the rose in `accountSections` and `formValidation`).

## 5. One colour per agent
`src/lib/agentColour.ts` + `components/console/agentMark.tsx`.

**Rule.** `preferred(id) = parseInt(last 8 hex digits of the id, 16) % 8`. With the roster at hand, walk the agents in id order (ids are uuid v7, so that is creation order) and give each its preferred solid slot, or the next free solid one. When all 8 are taken, do the same over the 8 outlined slots (white ground, coloured border and letter). Past 16, the preferred solid slot again.
- No new data: the menu already loads `useAgents` on every client page (same cache key). A NEW agent never changes an older one.
- The default roster leaves out deleted agents, so deleting one can move another only where the two had collided. A plain position in the list was rejected: deleting the first agent would recolour all the others.
- Roster not loaded yet: neutral grey square, so no wrong colour flashes. Agent not in the roster (deleted, on an old call): its preferred slot. No id on the wire (`QaSampleOut`, `RememberedCallerOut`, `PipecatCloudOverviewOut`): neutral grey. The other 29 wire shapes with `agent_name` carry `agent_id`.
- Admin: `useTenantAgents(slug)` inside a client gives the same colours the client sees. Fleet-wide lists use `preferred(id)`.

| slot | colour | white letter on it | as an outline letter, on white / canvas |
|---|---|---|---|
| green | #14804a | 4.98 | 4.98 / 4.61 |
| violet | #6b46d6 | 6.05 | 6.05 / 5.59 |
| orange | #c2500f | 4.72 | 4.72 / 4.37 (the tile itself is white) |
| navy | #1d4a8c | 8.71 | 8.71 / 8.06 |
| pink | #c02a78 | 5.46 | 5.46 / 5.05 |
| teal | #0b7c8c | 4.91 | 4.91 / 4.54 |
| ochre | #856300 | 5.55 | 5.55 / 5.14 |
| plum | #7a2e5d | 8.84 | 8.84 / 8.17 |

Nearest pair in normal sight is green and teal (OKLab distance 10.6). With red-green colour blindness several are close (5.5), so colour is never the only sign: the mark is `aria-hidden`, shows the initial, and the NAME is always printed beside it.

**Shape:** square, corners about 30%, bottom-left 2-3px. Sizes 22 (tables), 26 (menu), 36 (lists), 48 (agent page). Initial = first grapheme of the name (`Intl.Segmenter`, so a Telugu letter keeps its vowel sign); "?" if blank.

**Where:** menu agents; dashboard "agents now" and latest calls; roster and agent page title; call log column, call header, transcript side; inbound lines; number assignment; knowledge; performance filters and weeks; spend by agent; make a call; held leads; Find results; live panel; admin client agents, numbers, spend. NOT in campaigns. Not inside running sentences, selects or native menus. A chart split by agent may use the agent colour; a chart split by result never does.

## 6. Tests and guards
**Must keep passing unchanged:** contrast, contrastTokens, `tests/brand_tokens_test.py` (emails mirror `:root`), lightOnly, zIndex, responsive, noticeStyle, navDrawer, sidebarCollapse, shellNavigation, shellCounters, helpAndShell, clientPageTitle, viewAsShell, creditStrip, clientTrial, a11y, and the browser gate (public pages only: it never sees the console, so the console's composed colours have no browser check).

**New:**
1. `look.test.ts`: `lookFor` is undefined for every campaigns path (list, new, detail, edit, admin tab), with a slug named "campaigns" and `/jobs/campaigns` as traps.
2. `lookTokens.test.ts`: reads `:root` of `globals.css` and `look.css`. Every colour token in `:root` is redeclared in the look (nothing half cream). Then one table of pairs runs over BOTH sets: inks on surface, app, surface-muted and brand-soft; tones on their softs; on-action on action and its hover; brand and series at 3:1; white on the agent fills at 4.5.
3. `lookScope.test.ts`: every selector in `look.css` starts with `:root:has([data-look="whyb"])`; `data-look` is written only in `lookMarker.tsx`.
4. `agentColour.test.ts`: adding an agent keeps all slots; 16 agents get 16 different marks; the server's order does not matter; a missing id is neutral.
5. Campaigns unchanged: compare the `before/` photos of every campaigns route and its dialogs at 1440 and phone width after each shared change. This is the real guard: class tests cannot see a token change.

Tests that need edits: outcomeColours and stateDots, with their lanes; title tests in shellNavigation and helpAndShell only if the `h1` leaves the shell (it does not).

## 7. Order, risk, size
| step | what | risk | size |
|---|---|---|---|
| 1 | token indirections, `look.css`, `look.ts`, marker, tests 1-3; nothing converted | low, but it reaches every page: compare campaigns photos | M |
| 2 | `Section panel`, `data-pill`, `data-notice`, `ResultChip`, `AgentMark`, test 4 | low | M |
| 3 | client shell: menu, bar, page top, fallback, phone bar | **high**: every client route, many tests | L |
| 4 | one screen end to end (call log: table, chips, agent marks), then the other client lanes | medium | per lane |
| 5 | admin shell, then admin screens | medium | M |
| 6 | sign-in, signup, account chooser; `themeColor`; drop `CONVERTED` | low | S |

Steps 1-3 go first, by one person, before any screen lane writes code: every lane needs `PageTop`, `panel`, `ResultChip` and `AgentMark`.

## 8. Missing from the kit
`PageTop`, `Section panel`, `ResultChip` + `RESULT_FILL`, `AgentMark`, a panel list row (mark, name with a line under it, chip, button), a square chart legend.

## 9. Founder questions
None needed. Decided here: campaigns keeps its old menu and bar too; menu icons stay; agents stay under "Agents"; state words become tinted chips (reverses D-771, as his picture shows); refused and missed share red and the rest is grey (replaces eight outcome colours).
The WHYB name and logo are NOT part of this: branch `whyb/rename` (D-1127) owns them, per rememory. It also touches brand files, so expect merge conflicts in `sidebarCollapse.tsx`, `brand.tsx` and the layouts.

## 10. Bugs seen (not fixed)
- Title cut to "Campa..." at 1440 with live calls and a trial; the bar's right side is wider than the rail at 1024 (computed).
- `viewport.themeColor` `#fafafa` is neither palette, though its comment says it is `--app`.
- `font-medium` should have no visible effect anywhere (font finding in section 4).
- Two doc comments in `ClientSidebar.tsx` sit above the wrong constant (`BADGE_FILL`, `SIDEBAR_AGENTS_MAX`).
- `before/admin.png` shows "This operator screen stopped." at `/admin`. Cause not checked (sample data or a real fault). Until it is re-shot there is no "before" for that page.
