# Lane `public`: website, legal, sign-in, error and print pages

All paths are under `D:/Agency/calevate/.claude/worktrees/ui-colour/apps/web/`. Shorthand: `M/` = `src/components/marketing/`,
`A/` = `src/components/authn/`. Mapped from source on 14 Dec 2026; only `before/home.png` existed for this lane when this was
written, so every other page has not been seen as a photo.

Rule for every screen here: **no word changes**. The text arrays are the contract; the keep list names them with their line.
Converting means tokens, surfaces, spacing, pills and drawn screens. Legal text (`src/lib/legal/*.ts`) is hash-pinned
(`tests/legalContentHash.test.ts`) and is not opened at all.

---
## 0. What holds for the whole lane

### 0.1 How the look reaches these pages
- Public pages all render inside `<div data-marketing-root class="bg-app text-ink">` (`M/pageShell.tsx:318-335`, `MarketingPage`).
  Sign-in pages all render inside `AuthPageFrame` (`src/components/authPage.tsx:28`). Two edits opt in every page here.
- **Override the tokens on `<html>` through `html:has([data-look="whyb"])`, not on the wrapper div.** Otherwise the `<body>` ground stays
  cream (overscroll, short sign-in pages), and so does anything portalled to `document.body` (`A/stepUpPrompt.tsx:250`, dialogs,
  tooltips). `globals.css` already uses this `html:has(...)` pattern for `data-marketing-root`.
- **`lib/printDocument.ts` copies only the root and body classes into its print frame**, so a scope set by an attribute or by `:has()` on
  an ancestor is lost there and the printed page falls back to the old `:root` tokens. Invoice and receipt do not care (they use literal
  slate/white). The caller notice (another lane) prints the same way. Rule: printed documents use literals, or carry `data-look` themselves.
- `layout.tsx` `viewport.themeColor` is one value for the whole site (`#fafafa`, already out of step with today's `#f9f3e4`). Set
  `#F3F7F4` with the last lane, not the first.

### 0.2 The reference colours need four corrections for contrast (computed)
| Use | In mock.html | Ratio | Use instead |
|---|---|---|---|
| small grey text (`--text-faint`) | `#7b8b83` | 3.58 on white, 3.31 on canvas; needs 4.5 | `#5C6D65` (5.48 white, 5.07 canvas, 4.78 green tint) |
| green fill for dots, bars, icons (`--brand`) | `#1fae63` | 2.88 on white; `contrastTokens.test.ts` pins 3.0 | `#1AA05A` (3.38 / 3.12 on canvas) or `#189A56` (3.62 / 3.35). `#1FAE63` stays in the logo |
| white initial, green agent square | `#1fae63` | 2.88 | darker: `#178A4E` is still only 4.39 |
| white initial, orange agent square | `#e2702c` | 3.19 | `#B8521A` (4.93) |

Pass as drawn: white on `#00603B` 7.67, grey `#52635B` on canvas 5.90, and the five chip pairs (5.4 to 6.4). Amber and grey chart bars are
below 3:1, so their legend words must always stand beside them.
Proposed scope: app `#F3F7F4`, surface `#FFFFFF`, surface-muted `#EAF1EC`, line `#DFE8E2`, text `#10201A`, muted `#52635B`, action and
brand-strong `#00603B`, action-hover and brand-deep `#004D2F`, on-action `#FFFFFF`, brand-soft `#DEF5E7`.
`contrastTokens.test.ts` reads only the `:root` and `.dark` blocks, so **the new scope is untested until that test learns to read it**:
same commit as the tokens.

### 0.3 Shared website pieces (change once, every public page moves)
| Piece | File | Change |
|---|---|---|
| `CARD`, `CARD_LINK`, `HOME.panel`, KeptList, pricing `CELL` | `M/pageShell.tsx:70,121`, `M/home/band.tsx:73,81`, `M/estate/blocks.tsx:173`, `app/pricing/page.tsx:173` | 12px corners, 1px line, no resting shadow (44 lines in this lane use `shadow-card`/`shadow-raised`). Hover: line turns green, no lift |
| `CTA_PRIMARY`, `CTA_SECONDARY`, `PILL_LINK`, header "Get started" | `M/pageShell.tsx:96-115`, `A/marketingAccountNav.tsx:53` | 8px corners, deep green (arrives with `--action`), white secondary with 1px line. Keep focus ring, `touch:min-h-11`, `press`, the arrow |
| `Chapter` grounds | `M/home/band.tsx:31-39` | `app` canvas, `raised` white, `brand` green tint; **`dark` retired** (no large dark panels; used once, on Home) |
| `Eyebrow`, `PageIntro`, `PageHero`, `JumpLinks` | `M/pageShell.tsx:134,155`, `M/why/pageHero.tsx:17,75` | words and layout kept; jump links become white 8px chips. Grid texture stays (tests allow one, drawn from `--line`) |
| `ClosingCta`, `SiteHeader`, `MarketingFooter` | `M/pageShell.tsx:193,233`, `M/siteHeader.tsx:99` | white header and white closing panel, 1px lines |
| `SmoothScroll`, `Reveal`, `MockStage` | `M/motion.tsx`, `M/home/mockups/stage.tsx` | unchanged, except the print bug below |

**Keep list of the frame on every public page**
- Skip link, first focusable, lands on `<main tabIndex=-1>` (`M/pageShell.tsx:326-328`).
- Sticky header: logo (icon under 640px, wordmark above); page links from `xl` (Solutions, Industries, Why WHYB Voice, Pricing, ROI, Security,
  Resources, all from `PUBLIC_ROUTES.navLabel`); below `xl` the same list in a `<details>` menu (Escape, a tap outside or a choice closes it),
  with the account row in it below `sm`.
- Account corner (`A/marketingAccountNav.tsx`): signed out "Sign in" (from `sm`) and "Get started"; signed in "Your console" / "Go to your
  console" and "Your account". Both layers are in the page; the hidden one is `inert`.
- Footer: lockup with tagline; "Site" links (Home + nav); "More" links (`FOOTER_ROUTES`); "Legal" links (all of `LEGAL_DOCUMENTS`);
  the one-line description.
- Reduced motion: no animation. No script: everything visible, every `<details>` works.
- Page titles, descriptions, canonical, link preview, JSON-LD, `/robots.txt`, `/sitemap.xml`, `/version.json`: no visual change.

### 0.4 Drawn screens ("mockups"): making them match the new console
Kit: `M/home/mockups/kit.tsx` (`Bar, Avatar, StatusPill, Tag, MaskedPhone, Chip, Panel, Window, Waveform`), `stage.tsx` (`MockStage`).
Rules pinned by `tests/homeMockups.test.ts`, `industryMockups.test.ts`, `interiorMockups.test.ts`: no heading, paragraph or list elements; no
unprefixed width over 280px; no diallable number; no score, percentage or certification in the security drawings. Also: no rupee figure
(`₹ ••,•••`), no provider name. `MockStage label` is the picture's spoken description: keep each word for word.

1. **`Window`**: drop the three browser dots and the shadow; draw the console frame (white panel, 1px line, 12px corners, title left, action right).
   From `lg`, the hero and `LeadsWorkspace` windows also get a slim white menu, selected row green, labels read from `lib/clientNav.ts`.
2. **`StatusPill` / `Tag`** already wrap the real `console/statusPill`, so the new filled pills arrive with the scope. The stage colours do not:
   `kit.tsx:77` (`LEAD_TONE`) **has already drifted** from the console's `LEAD_STAGE_DOT` (`components/ui.tsx:614`): drawn interested is green, hot
   amber, lost grey; the console has blue, green, orange. Replace the local table with the one shared map (won/booked green, interested blue,
   call back amber, missed/refused red, others grey). The `sky` and `violet` tags (`kit.tsx:94`) get their real meaning: "Call-back" amber, "Being read" grey.
3. **`Avatar`**: callers keep a round initial. The **agent** gets the speech-corner square wherever a drawing names one ("Front desk" in
   `callCards.tsx:84` and `featureMockups.tsx:77`, the voice picker).
4. **`Panel`**: no shadow, except the cards that really float over a window (hero `CallCard`/`LeadCapturedCard`, the opened lead in `LeadsWorkspace`).
5. Raw colours left: `bg-white` switch knobs (`M/solutions/solutionMockups.tsx:33`, `M/security/mockups.tsx:248`), `bg-white/80` (`kit.tsx:233`).

| Drawing | File:line | Real screen it draws | Used on |
|---|---|---|---|
| `CallCard`, `LeadCapturedCard` | `M/home/mockups/callCards.tsx:66,103` | live call, lead | home, sign-in and signup aside, /why |
| `SampleLeadHeader/Row`, `HeroProduct` | `callCards.tsx:159-191`, `heroProduct.tsx:38` | Leads list | home, /roi |
| `FieldListMock`, `LeadRecordMock` | `stepMockups.tsx:17,62` | Lead details settings, one lead | home, /why |
| `CallDetailMock` | `featureMockups.tsx:53` | one call | home |
| `AnsweredMini, FollowUpMini, QualifiedMini, RowsMini` | `featureMockups.tsx:148-252` | Dashboard calls, lead journey, Leads | home, /solutions |
| `CampaignBoardMock`, `LaunchCheckMock` | `featureMockups.tsx:293,370` | **Campaigns**, campaign checks | home, /solutions, /security |
| `VoicePickerMock` | `featureMockups.tsx:421` | agent Voice | home |
| six vignettes | `capabilityVignettes.tsx:28-158` | Calls, contact states, Leads, Call-backs, Delivery log, Knowledge | home, /why |
| `LeadsWorkspace` | `leadsWorkspace.tsx:63` | Leads with one lead open | home |
| six job drawings | `M/solutions/solutionMockups.tsx:59-436` | Call logs, **New campaign**, Leads + Performance funnel, Call-backs, Integrations, Knowledge | /solutions |
| four billing drawings | `M/pricing/billingMockups.tsx:49-174` | Billing tabs | /pricing |
| `RoiConsoleMock` | `M/roi/consoleMockups.tsx:29` | Billing usage + Leads | /roi |
| seven security drawings | `M/security/mockups.tsx:49-297` | Transcript, audit log, calling hours, Do not call, Call notices, caller notice, Team | /security |
| `WhyHeroMock, BusyHourMock, DialRulesMock, RecordedVsSortedMock` | `M/why/mockups.tsx:24-139` | Transcript, live calls, **campaign progress**, lead | /why |
| `IndustryCallMock` (4 trades) | `M/industries/industryCall.tsx:263` | one call | /industries |
| `LeadStatusSample`, `RedactedSample` | `M/resources/samples.tsx` | stage pills, masked text | /resources |

- **Campaign drawings** (bold): the real campaigns screens keep their look, so here only the frame and tokens change; structure, words and progress
  order stay. They are built from the website kit and import nothing from `campaigns/**`.
- **Drawn labels no longer found in the console source** (searched `src/app/c`, `src/components`, `src/lib`): "Before you launch", "Review this launch",
  "Calls go out between 9am and 9pm IST only.", "Anyone already on your do-not-call list is dropped as it starts.", "Agent published", "Key points in
  this call", "View the lead this call created", "Only call during specific hours", "needs follow up", "Your endpoints", "Add something", "Your credit
  and what it costs a minute", "Billed calls this month", "How long you keep it" (some may be composed or sent by the server: check each on the
  finished screen). `AnsweringMock` also says the recording notice comes "after the opening line"; since D-971 it is said inside it. Update these
  with the owning lane's final words; they are drawing labels, not page copy.

---
## 1. Home `/` (`src/app/page.tsx`, `M/home/*`)
**Who**: anyone, signed in or not. From search, the logo, footers, 404 and error exits.
**Keep list** (the order is tested, `publicLanding.test.tsx:760`)
1. Hero (`hero.tsx`): language line, h1 with "nobody answered" marked, two paragraphs, "Get started" to `/signup`, "See how it works" to `#how`, four ticked
   claims (`:44`), `HeroProduct` in two layouts (phone: two cards; desktop: window with floating cards).
2. `#problem`: three problems (`problemAndPromise.tsx:29`). `#outcomes`: four outcomes with drawings (`:44`).
3. `#how`: three numbered steps with drawings (`howItWorks.tsx:20`).
4. `#capabilities`: large call drawing and six capabilities with drawings (`whatItDoes.tsx:58`).
5. `#languages`: two paragraphs, voice picker drawing, the same question in Telugu, Hindi and English with `lang` set (`languageAndTrade.tsx:38`, words from
   `lib/founderLines.json`). `#industries`: four tabs (`M/industryTabs.tsx`; arrows, Home, End), each with question, starting fields, test-suite dot and sentence,
   result chips, advantage; then the "Nothing is locked" paragraph.
6. `#leads`: leads workspace drawing. `#sales`: three numbered points, campaign drawing, closing paragraph (`teamReceives.tsx:44`).
7. `#cost`: calculator (section 4), five points a headcount cannot see (`cost.tsx:52`), "Worth a conversation?" with button and three promises (`:88`).
8. `#trust`: launch check drawing, two `<details>` ("See all four", "Where each part runs" with sub-processor link), data promises, tested scenarios, legal link
   (`trust.tsx`; words from `lib/marketing/compliance.ts`).
9. `#faq`: eight native `<details>` (`M/faq.tsx:52`).
10. Closing (`closing.tsx`): heading, button, "Write to us" only with a contact email; "Already a client" with `/c/your-slug` and Sign in; development-only
    "Open {slug}"; "New here" or "Not a client yet" and its sentence by `SIGNUP_OPEN`, with the email line only when signup is closed.
States: rate card missing = "The comparison cannot run right now"; reduced motion; no script. Deep links: every `#id` above.
**Wrong today**: (1) a full-width dark green chapter, about an eighth of the page, breaks "no large dark panels"; (2) cream ground and navy pill buttons, not the
product it sells; (3) drawn screens use the old pills, browser dots and wrong stage colours; (4) border plus shadow on nearly every panel; (5) colour carries little meaning.
**What changes**: the hero stays centred; the drawn console brings the colour. Grounds: hero, problem canvas; how white; does canvas; languages **white**; leads
**green tint** (was dark) with white panels and ink text; cost canvas; trust white; questions canvas; closing white. The leads chapter keeps its rank through heading size.
Title and summary: the existing h1 and first paragraph. No new data read.
**Shared**: `StatusPill` through the drawing kit; campaigns use it too, so only the scope may restyle it.
**Tests**: `publicLanding`, `homeMockups`, `heroEntrance`, `flatRateCardCopy`, `voiceNotOffered`, `genericCopyGuard`, `publicVendorNames`, `seo`, `a11y`,
`browser/publicPages` (real Chromium contrast at two widths). **Risk medium** (many copy guards). **Size L**.

## 2. `/pricing` (`src/app/pricing/page.tsx`, `M/rateCard.tsx`, `M/pricing/billingMockups.tsx`)
**Keep**: title and opening text made from the live card (two branches each); three jump buttons, the middle one only when `worked_month` exists; `#self-serve` with
three heading variants, two paragraphs, `RateCard` (voice radio group that works without script, opens on the headline voice, held-voice notice, packs as columns
on wide and rows on phone, "Lowest rate" only when the ladder falls), billing step with example; "Calling a lot?" note; `#worked-month` rows, caveat, no-GST line,
registered-buyer note; `#controls` prepaid credit, two ceilings, checkable invoice, four drawings; `#metered` three meters; `#platform-fee` (none today, or the amount);
"The same product, whatever you pay", links, "Compare it against hiring"; closing. State: no card = no price anywhere, and it says so.
**Wrong**: the price is a sentence inside a headline; the rate table looks like any other card; the best pack is marked only by a faint tint.
**Changes**: the rate card becomes the first white panel, best-value column on green tint with a green rule and its words; held-voice notice amber; the rest plain white panels.
**Tests**: `marketingPages`, `workedMonth`, `voiceNotOffered`, `flatRateCardCopy`, `a11y`, browser gate. **Risk medium** (money). **Size M**.

## 3. `/roi` (`src/app/roi/page.tsx`)
**Keep**: "You type" three inputs, arrow, "You get" two outputs; `#calculator` heading, "Nothing here is submitted anywhere" paragraph, calculator; `#against` three cases;
`#console` drawing; last section with two links; closing. **Wrong**: the summary tiles look like controls. **Changes**: panels only. **Tests**: `marketingPages`, `roi.test.ts`,
`noticeStyle` (allow-list). **Risk low, S**.

## 4. Savings calculator (`M/roiCalculator.tsx`, 1323 lines; on `/` and `/roi`)
**Keep, inputs**: mode (2 cards); calls a day; call length (label and hint change by mode); two more controls in the two-stage mode; telecaller cost; "Adjust assumptions"
`<details>` with voice (prices, held-voice reason), how you pay (list rate and every pack with talk minutes), hours covered (3), working days, calls per person, talk hours, base pay.
Every control is number box + slider + unit + hint. Optional lead value (checkbox, 2 controls).
**Keep, results**: people needed with explanation; shift sentence; cost lines; WHYB Voice card with rate, voice and pack sentence and the pack link; both cards in two-stage form; verdict in
six branches; freed-hours line; long-call hint; business-hours hint; pipeline value; "How we calculate this" in full; the rate-card-missing panel.
**Wrong**: inputs and answer weigh the same; the answer is found last on a phone. **Changes**: inputs in one white panel, results beside it; WHYB Voice's figure on green tint in deep green, the
hiring figure plain; the verdict as a green or amber pill beside its sentence. No arithmetic touched.
**Tests**: `publicLanding` (from line 1274), `roi.test.ts`, `flatRateCardCopy`. **Risk medium**; whyb changes 36 lines here, so convert after that merge. **Size M**.

## 5. `/solutions`, `/industries`, `/why-whyb-voice`, `/security`, `/resources`, `/partners`
- **/solutions**: six jump links; six sections (`SOLUTIONS`, `page.tsx:108`), each with eyebrow, title, opening, "What happens", drawing, "What you set up", "What it does not do"; closing note
  with two links; CTA. Ids: answering, follow-up, qualification, appointments, delivery, answers. Ticks green, crosses red on white. **M, low**.
- **/industries**: four jump links with icons; per trade (`lib/marketing/industries.ts`) problem, call drawing, question, starting fields (`data-seed-fields` is read by a test), result chips,
  advantage, typical set-up, suite dot and sentence; "Not one of these four?"; CTA. **M, low**.
- **/why-whyb-voice**: hero drawing; `#beyond-headcount` five cards with drawings and ROI link; `#your-team` three numbered cards, two closing lines; CTA. **S**, medium only for the rename.
- **/security**: five jump links; hero drawings (transcript, audit log); four rules with drawings; "Before a first outbound call" with two paragraphs and drawing; where it runs, three links, the
  no-certification statement; data promises, two paragraphs, roles drawing; tested scenarios and the no-score sentence; all legal documents; CTA. `lib/marketing/compliance.ts` is pinned word for word. **M, low**.
- **/resources**: three jump links; nine numbered reading links; legal documents; glossary of 15 terms with an index and `#term-...` anchors, two with samples; CTA. **S, low**.
- **/partners**: three jump links; three steps; reward sentence from the API (amount, or "being finalised"); eight terms, the third with the minimum from the API; two legal links; CTA. **S, low**.
**Wrong today (all six)**: the same cream cards page after page; old drawings; pills used as plain links. **Changes**: the shared pieces do nearly all of it; canvas and white alternate; at most one
tinted block a page. **Tests**: `marketingPages`, `interiorMockups`, `industryMockups`, `publicVendorNames`, `knowledgeClaims`, `noticeStyle`, `a11y`, browser gate.

## 6. `/trust`, `/at-a-glance`, `/developers`, `/telugu`, `/business-types`, `/jobs/*` (5), `/compare/*` (3)
Built from `M/estate/blocks.tsx` and `jobPage.tsx`; from the footer's "More" links and from each other.
- **Keep, shared bands**: `KeptList` rows (claim, how, source link); `WorkedMonthBand` (rows and caveat, or "could not be loaded" and a link); `DialRulesBand` (four rules with document links);
  `TeluguBand` (hidden while its copy is `null`); `NextReads` cards.
- **Trust**: five jump links, 3 + 6 + 4 + 2 rows, four "not claimed" lines, security link. **At a glance**: five jump links, 5 + 3 + 5 + 4 rows, worked month.
- **Developers**: key steps, request sample, six conventions, one table per API group (`API_GROUPS`), webhook events, signature text and sample; tables and samples scroll in named regions.
- **Telugu**: four points, "No accuracy figure, on purpose". **Business types**: every type with calls, field chips, note, `#type-...`. **Jobs**: opening, ordered steps, "Yours to set", other jobs.
- **Compare** (`human-telecaller`, `ivr`, `calling-software`): **404 in production** (`COMPARE_PAGES_PUBLISHED = false`), seen only in development with the "Draft for review" strip; 3-column table,
  written and recheck dates, when the other wins. Keep it hidden.
- **Wrong**: long claim rows with no visual anchor; source links look like body text. **Changes**: `KeptList` one white panel with hairline rows, claim left, how right, source a green link; code samples stay in a light
  well; the draft strip becomes amber. **Tests**: `estatePages`, `workedMonth`, `a11y`, browser gate. **Risk low. Size M for all of them together**.

## 7. `/status` (`src/app/status/StatusScreen.tsx`)
**Keep**: title; live sentence (checking, could not load, could not check again with the last time, all working, some problems); "Try again" only on error, with its pending state; "Right now" / "At the last check" list
with name, icon and word; updated time; "Recent problems": none in 90 days, or title, Ongoing/Resolved, started, resolved time.
**Wrong**: the overall answer looks like body text; states are small coloured words. **Changes**: the live sentence is the summary line with a green, amber or red square before it; states are filled pills (green working, amber
degraded, red outage); incidents amber (ongoing) and grey (resolved); "Try again" top right. All data is already read. **Tests**: `statusScreen`, `lineProtection`. **Risk low, S**.

## 8. `/signup` (`src/app/signup/*`)
**Who**: new owners, from every "Get started" and the sign-in page; `?partner=CODE` fills the partner code.
**Keep**: aside with call and lead drawings (`A/authShowcase.tsx`). States: loading; options failed with retry; signup closed (email line, sign in); paused with try again; not signed in = create account (`A/createAccountForm.tsx`: Google when
on, work email, six-digit code, name, password with its rule, resend countdown, different address, status line, "Already have an account?"); address not confirmed (link, "I have done that"). Form: business name; web address as a line with Free tick and Change, or as a
field with taken, suggestion and rule text; kind of business (loading, failed); billing email; partner code; agreements tick with document links; pledge text and tick; agreements-changed notice; server problems with unowned-field list; submit and the two lines
under it. Success: "{name} is set up", address and role, next steps, trial line, "Meet your agent".
**Wrong**: cream card on cream; optional fields weigh the same as required ones. **Changes**: white panel on canvas, deep green button, aside drawings on green tint. Agreement and pledge words come from the server, unchanged.
**Tests**: `signup`, `signupClosed`, `slugDerivation`, `signInOptionsFromServer`, `formValidation`, `authCopyLength`, `auditW1Auth`. **Risk medium** (the entry door). **Size M**.

## 9. Sign-in family (`src/app/(auth)/auth/**`, `/invite`, `/oauth/callback/[provider]`)
Frame: logo to `/`, realm label, offline banner, voice-wave canvas (public doors only; a test pins that signed-in account pages have none), Privacy and Terms, build stamp, optional aside.
| Route | Keep |
|---|---|
| `/auth/sign-in` | session-ended toast, guest redirect, Google and divider, email, password with show, forgot link, "Signed out on this device only" notice, errors, code step (six boxes, sends itself, shake, resend countdown, different address), invite hint, "New to WHYB Voice?", aside |
| `/auth/forgot-password` | address field, the same answer for every address, two hints, try another address, back link |
| `/auth/reset-password`, `/auth/accept-invitation` | missing-code notice and remedy, dead link with a way out, two password fields with rule and mismatch; invite also has Google, optional name, and the role explained after joining |
| `/auth/google/callback` | working, cancelled, failed, invitation for another address |
| `/auth/account` | back link; name, business, role; email with Verified/Not verified and code panel; password row, form and hint; mobile number row (add, check, change, remove with confirm, `#` deep link); sessions (this browser, every device with confirm); web address; what you can do; skeletons; failure with retry; not-linked text |
| `/auth/admin` and its `sign-in`, `forgot-password`, `reset-password`, `bootstrap` | the same in operator words; two-factor pill, 14-day stay-signed-in switch, idle countdown dialog, "Confirm it is still you" dialog, invitation-only line |
| `/invite` | skeleton, then forwards the token |
| `/oauth/callback/*` | connecting, not connected (close window, or open console), connected with the way back |

`A/sessionGate.tsx` states, also used by both consoles: checking, code still needed, could not check (retry, sign in), signed out.
**Wrong**: cream card on cream over a textured canvas; the account page is hairline rows with no panels. **Changes**: white 12px panel on canvas; the voice wave turns deep green by itself (it reads `text-brand-strong`); account pages take the console
pattern: title, the existing name/business/role line as the sentence, white panels Sign-in, Contact, Sessions, Account; Verified green, Not verified amber.
**Shared**: `NoticeBox`, `ActionButton`, `Section`, `ConfirmDialog`, `Skeleton` are **also used by campaigns**: restyle only through the scope.
**Tests**: `auth`, `authn*`, `changePassword`, `adminAuth`, `adminMfa`, `adminStepUp*`, `staySignedIn`, `ownMobileNumber`, `emailVerificationPanel`, `voiceWave`, `authPageTitles`, `accountSettings`. **Risk medium. Size M**.

## 10. Legal `/legal` and `/legal/[slug]`, 8 documents (`src/app/legal/*`, `src/lib/legal/document.tsx`, `src/components/legal/*`)
**Keep**: index: intro and every document card with its summary. Document: breadcrumb, title, summary, "Who it applies to", "In force from", Print; contents (sticky rail from `lg`, a disclosure with a count below it, current section marked); copy-link button beside every
heading, announcing copied or failed; paragraphs, lists, definitions, tables that become labelled rows, Note and Important boxes; other documents; back to top; draft banner and highlighted tokens if a fact were missing; unknown name = 404. Deep links: every section id.
**Wrong**: raw amber classes instead of tokens (`document.tsx:80,252,265,385`); contents, text and masthead share one flat cream ground. **Changes**: masthead on canvas, text column in one white panel, table heads on canvas, Note green, Important amber tokens. The 68-character
measure and type sizes stay.
**Print today**: the Print button calls `window.print()`; the page hides the site header, footer, breadcrumb, contents, copy buttons, Print, other documents and back-to-top (`PRINT_WITHOUT_CHROME`, `document.tsx:416`), turns text black and keeps headings with their text. With a white panel added, also
give it `print:border-0 print:bg-transparent print:p-0` and never `break-inside-avoid`. These pages set no paper size (the printer's default); invoices set A4 with 16/14mm margins. Leave that.
**Tests**: `legal`, `legalReader`, `legalContentHash`, `legalRegister`, `legalVendorNames`, `simpleCopyLegal`, `responsive`. **Risk low for the look, high if a word moves. Size S**.

## 11. Invoice and receipt, the documents themselves (`components/invoiceDocument.tsx`, `receiptDocument.tsx`, `billing/documentParts.tsx`)
Opened from Billing statements, the receipt sheet, and the admin account's Invoice; those screens belong to the billing and admin lanes.
**Keep**: "TAX INVOICE" or "BILL OF SUPPLY", number, month, generated time; "This is not a tax invoice" with its note; billed by (legal name, address, GSTIN, state); billed to (name, email or its absence, GSTIN or the no-credit sentence); place of supply and basis; lines (description, SAC, quantity, unit,
amount, the rate at its published precision); "No charges this month"; minutes, calls, included minutes; signature sentence on tax invoices; subtotal, each tax head, total. Receipt: reference, received on, for, paid by, paid to, amount, parts sentence, note.
**Wrong**: near-black table head and slate greys, unrelated to the brand. **Changes**: literal colours only: table head `#00603B` with white text, party boxes `#F3F7F4`, lines `#DFE8E2`. Prints through `printDocument` (A4, colours kept). Keep `print:min-w-0`, `print:overflow-visible` and the ruled totals.
**Tests**: `clientInvoice`, `billingDocuments`, `adminInvoice`, `contrast`. **Risk low, S**.

## 12. Error, not found, waiting, link preview
- `app/error.tsx`, `app/global-error.tsx` with `FailureScreen` (`components/failureScreen.tsx`): heading, detail, what to do, error code, Try again, exits (homepage, console), automatic reload for a missing file. `global-error` carries literal colours in case the stylesheet is gone: set the new ones.
- `app/not-found.tsx` with `notFoundPage.tsx`: drawing (`illustration/disconnectedCall.tsx`, all tokens, turns green by itself), words, exits that depend on the address (admin, console, legal, other).
- **No page in this lane has a `loading.tsx`**; its waits are the skeletons listed above. The loading and error files under `c/[slug]` and `admin` belong to the console lanes but use the same `FailureScreen`.
- `opengraph-image.tsx` holds its own colours; whyb is editing it now (uncommitted). `UpdateWatcher.tsx:197` has cream fallbacks for "Updating WHYB Voice…".
**Wrong**: error exits are three equal buttons on a bare page. **Changes**: one white panel on canvas, first action green. **Tests**: `globalStates`, `seo`, `updateWatcher`. **Risk low, S**.

---
## Merging with `whyb/rename` (branch tip 04a526868 plus uncommitted logo work)
The branches split at `cabab5a8d`; ui/colour is 131 commits ahead of that point.

**My files that whyb also changes** (mostly 1 to 5 lines: the name in copy)
- `src/app`: page, layout, error, global-error, not-found, opengraph-image, icons; pricing, roi, security, solutions, industries, resources, partners, status/page, signup/page, signup/layout, legal/page, legal/[slug]/page, oauth layout; (public) at-a-glance, business-types, compare, developers, telugu,
  trust; the (auth) layouts, auth/sign-in/page, auth/admin/sign-in/page. **`why-whyb-voice` becomes `why-whyb-voice`.**
- `M/`: pageShell, faq, roiCalculator (36), industryTabs, industries/industryCall, solutions/solutionMockups, why/mockups; home/closing, cost, hero, languageAndTrade, problemAndPromise, teamReceives, whatItDoes; home/mockups/callCards, featureMockups, leadsWorkspace, stepMockups, demoCall.json.
- `src/components`: authPage, brand (23 added, 33 removed), invoiceDocument, notFoundPage, UpdateWatcher; `A/`: adminIdleTimeoutModal, createAccountForm, marketingAccountNav, sessionGate, sidebarSignOut.
- `src/lib`: legal/* (with versions and hashes), marketing/{businessTypes, compare, industries, jobs}, seo/*, site.ts, roi.ts. `public/brand/*`, icons, manifest. Most of the tests named above.

**My files whyb does not change (safe to convert now; they hold most of the look)**
- `globals.css`; `M/` siteHeader, motion, menuDisclosure, rateCard; home/band, howItWorks, trust, questions; home/mockups/kit, stage, heroProduct, capabilityVignettes; pricing, roi/consoleMockups, security, resources, estate, why/pageHero.
- `status/StatusScreen`, `signup/SignupTicks`, `invite`, `components/legal/*`, `failureScreen`, `billing/documentParts`, `receiptDocument`, `illustration/disconnectedCall`, `illustration/voiceWave`, and the other `A/` forms.

**Rules**: (a) convert the whyb-free shared pieces first; (b) in files both change, edit class strings only and never re-wrap or move a line that holds the product name; (c) leave logo, icons, `brand.tsx` and `opengraph-image.tsx` to whyb; (d) in `lib/legal` touch only `document.tsx`
(whyb changes one line of it, in the draft banner); (e) merge whyb **before** converting `why-whyb-voice`, `roiCalculator.tsx`, `invoiceDocument.tsx`; (f) "WHYB Voice" is longer than "WHYB Voice": photograph headings and narrow choice cards at 360px after the merge.

## Order I would convert in, and why
1. Token scope with the contrast test that reads it; `MarketingPage` and `AuthPageFrame` opt in. Every page here changes colour with no layout risk.
2. Shared website pieces (0.3), including the dark chapter. Whyb-free except `pageShell.tsx` (one line).
3. Error, not found, status, legal: small, few dependencies.
4. Sign-in family, then signup.
5. `/trust` group, resources, partners. 6. Pricing; then calculator and ROI after the whyb merge.
7. Drawings with home, solutions, industries, why, security **last**: they must copy console screens that are already final.
8. Invoice and receipt, with the billing lane. 9. Theme colour and link-preview picture.

## Missing from the shared kit
- Agent square with the speech corner and one steady colour per agent (nothing like it exists), with a text-safe colour list and an 11px drawing size.
- One exported result/stage colour map used by console, drawings and status (today `LEAD_STAGE_DOT`, `OUTCOME_DOT` and the drawn `LEAD_TONE` are separate).
- Filled result pill with the `mini` size (today's `StatusPill` is a dot and ink text).
- Page top (title, one sentence, main action right) usable outside the console shell, for account pages and status.
- A light code-sample well, and a print reset for white panels.

## Questions only the founder can answer
None. Decided here: the dark home chapter becomes green tint; the website keeps its large type and centred hero; buttons go from pills to 8px corners; legal, agreement and compliance words untouched; campaign drawings keep their structure.

## Bugs seen, not fixed
1. **Printing a website page other than legal loses content**: `Reveal` (`M/motion.tsx:191`) keeps every block below the first screen invisible until it is scrolled to. `before/home.png` shows the empty bands, and band headings use it too, so `/trust` and `/at-a-glance` are affected. Needs a print reset;
   the photo script must scroll the page first.
2. `/resources` says "Six pages" above nine links (`resources/page.tsx:317`, `READING` at `:57`).
3. `/resources` promises "the six sentences this website will not say" on the Why page; that section is not there any more (`resources/page.tsx:77`).
4. Drawn stage colours disagree with the console, and several drawn labels are out of date (0.4).
5. On whyb, `/why-whyb-voice` is renamed and I found no redirect for the old address in that worktree: old links and search results would get a 404 unless the old domain is redirected elsewhere.
6. `theme-color`, `global-error` and link-preview colours were left behind at the last palette change.
7. `tests/contrastTokens.test.ts` describes a "legal paper" colour set inline in `document.tsx`; nothing sets it now.
8. `closing.tsx`: with signup open, the "New here" link still reads "How to get one", beside a main button that opens signup directly.
