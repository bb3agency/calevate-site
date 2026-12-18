import { QueryClient } from "@tanstack/react-query";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import DashboardPage from "@/app/c/[slug]/page";
import type { Stats } from "@/lib/api/analytics";
import type { CallSummary, Dashboard, Me } from "@/lib/api/client";
import type { AccountReadiness } from "@/lib/api/readiness";
import type { UsagePanel } from "@/lib/api/hooks";
import type { Wallet } from "@/lib/api/wallet";

import { activeTrialBlock, agentRow } from "./fixtures/sharedReads";
import {
  NO_BUSINESS_COPY,
  PLATFORM_LEAD_STAGES,
  browserOffline,
  problem,
  renderClientPage,
  stillLoading,
} from "./harness";
import { businessProfileFixture } from "./businessProfileFixture";
import { NO_FORWARDING_ROUTES } from "./fixtures/forwarding";
import { COST_PER_RESULT, COST_PER_RESULT_ROUTE } from "./fixtures/proof";

/**
 * The dashboard — the screen a client looks at to decide whether the product is
 * working, and therefore the screen where a comfortable lie does the most damage.
 *
 * The design this was built from arrived full of mock numbers, and the first wiring
 * pass kept them as FALLBACKS (`dashboard.data?.calls_7d ?? 5430`). That is the exact
 * failure this file exists to prevent: a client whose calls have stopped, or whose
 * session has expired, would have been shown 5,430 calls and a healthy trend. The
 * assertions below are therefore mostly NEGATIVE — they are about what must not be on
 * screen when the server has not said it.
 *
 * Four claims, in falling order of what a wrong answer costs:
 *
 * 1. A failed dashboard request renders a refusal, never figures. "Some number" is
 *    indistinguishable from "your number" to the person reading it.
 * 2. A zero is rendered as zero. The tile that says 0 calls today is the tile that
 *    makes an owner ring us, which is the entire point of the screen.
 * 3. The recent-calls rail prints `caller_e164` in full (D-436) and never puts it in a
 *    URL — the rail is the fastest route from "somebody rang" to ringing them back, and
 *    a link target is still the one place a number may not go (hard rule 6).
 * 4. The after-hours tile says WHICH definition produced its number, because a guess
 *    and a fact must not render identically (`after_hours_basis`).
 */

const ME: Me = {
  user_id: "u1",
  realm: "client",
  role: "owner",
  permissions: ["calls:read", "leads:read", "billing:read"],
  impersonating: false,
  withheld_acts: [],
  organization: {
    id: "o1",
    name: "Sri Clinic",
    slug: "acme",
    status: "active",
  },
};

/** A dashboard where nothing has happened yet — the state most likely to be faked. */
const EMPTY_DASHBOARD: Dashboard = {
  calls_today: 0,
  calls_7d: 0,
  leads_new_7d: 0,
  hot_leads_open: 0,
  calls_prev_7d: 0,
  calls_connected_7d: 0,
  calls_not_connected_7d: 0,
  leads_new_prev_7d: 0,
  avg_duration_s_7d: null,
  sentiment_split: {},
  outcome_split: {},
  after_hours_captured_7d: 0,
  after_hours_basis: "default_window",
  // A decimal AS A STRING (hard rule 7) and required — never null. This fixture said
  // `null`, so the "minutes used" tile was only ever rendered in its absent state.
  minutes_used_month: "0",
  daily_7d: [],
};

/** Seven IST days, oldest first, as the API zero-fills them. */
const WEEK: Dashboard["daily_7d"] = [
  {
    ist_date: "2026-08-07",
    total: 4,
    completed: 3,
    no_answer: 1,
    failed: 0,
    in_flight: 0,
  },
  {
    ist_date: "2026-08-08",
    total: 0,
    completed: 0,
    no_answer: 0,
    failed: 0,
    in_flight: 0,
  },
  {
    ist_date: "2026-08-09",
    total: 6,
    completed: 4,
    no_answer: 1,
    failed: 1,
    in_flight: 0,
  },
  {
    ist_date: "2026-08-10",
    total: 0,
    completed: 0,
    no_answer: 0,
    failed: 0,
    in_flight: 0,
  },
  {
    ist_date: "2026-08-11",
    total: 2,
    completed: 2,
    no_answer: 0,
    failed: 0,
    in_flight: 0,
  },
  {
    ist_date: "2026-08-12",
    total: 9,
    completed: 7,
    no_answer: 1,
    failed: 1,
    in_flight: 0,
  },
  {
    ist_date: "2026-08-13",
    total: 3,
    completed: 1,
    no_answer: 0,
    failed: 0,
    in_flight: 2,
  },
];

/** The last 7 IST days against the 7 before, as `/v1/analytics/stats` sends them. */
function stats(
  over: Partial<Record<Stats["metrics"][number]["key"], Partial<Stats["metrics"][number]>>> = {},
): Stats {
  const metric = (
    key: Stats["metrics"][number]["key"],
    value: string | null,
    previous: string | null,
    change: string | null,
    higher = true,
  ) => ({ key, value, previous, change_pct: change, higher_is_better: higher, ...over[key] });
  return {
    window: { days: 7, from_date: "2026-08-07", to_date: "2026-08-13", timezone: "Asia/Kolkata" },
    previous_window: { days: 7, from_date: "2026-07-31", to_date: "2026-08-06", timezone: "Asia/Kolkata" },
    metrics: [
      metric("calls", "0", "0", null),
      metric("answered", "0", "0", null),
      metric("answer_rate_pct", null, null, null),
      metric("leads", "0", "0", null),
      metric("hot_leads", "0", "0", null),
      metric("avg_duration_s", null, null, null),
      metric("talk_minutes", "0.0", "0.0", null),
    ],
  };
}

/** No agent scored yet: the account's readiness read with nothing on the roster. */
const NO_READINESS: AccountReadiness = {
  score: null,
  agents: [],
  top_fixes: [],
  computed_at: "2026-08-13T05:00:00Z",
};

const USAGE: UsagePanel = {
  month: "2026-08",
  minutes_used: "120.5",
  calls: 41,
  // Both voice qualities, always, named by the server (D-547).
  clear_minutes: "120.50",
  clear_charges_inr: "602.50",
  clear_label: "Clear",
  studio_minutes: "0.00",
  studio_charges_inr: "0.00",
  studio_label: "Studio",
  included_minutes: 500,
  overage_minutes: "0",
  // BOTH SPELLINGS: the wire carries the deprecated pair beside the new one
  // for one release (hard rule 8 step 1, D-558), with identical figures.
  overage_minutes_base_rung: "0",
  overage_minutes_second_rung: "0",
  overage_minutes_premium: "0",
  overage_minutes_value: "0",
  overage_cost_inr: "10159.00",
  overage_rate_inr: "6.5000",
  overage_rate_second_inr: null,
  overage_rate_value_inr: null,
  // D-455: the model surcharge, unset on every plan today.
  llm_surcharge_rate_inr: null,
  llm_surcharge_minutes: "0.00",
  llm_surcharge_inr: "0.00",
  llm_surcharge_tiers: [],
  monthly_fee_inr: "4999.00",
  // The server's total: ₹4,999.00 retainer + ₹10,159.00 overage + ₹0.00 upgrade.
  month_charges_inr: "15158.00",
  cap_minutes: null,
  minutes_left: null,
  capped: false,
  spend_used_inr: "10159.00",
  trial: { active: false, days_remaining: null, ends_at: null },
  trial_absorbed_inr: "0.00",
  plan_tier: "managed",
  credit_balance_inr: null,
};

/**
 * A prepaid wallet with money on it — the state most accounts are in, now that prepaid is
 * what an account gets unless an operator deliberately puts it on a retainer.
 */
function wallet(over: Partial<Wallet> = {}): Wallet {
  return {
    tenant_id: "o1",
    prepaid: true,
    balance_inr: "3400.00",
    is_low: false,
    low_balance_threshold_inr: "200.00",
    low_balance_alert_chosen: false,
    granted_inr: "0.00",
    paid_inr: "2500.00",
    trial: null,
    outbound_stopped: false,
    runway: {
      basis: "projected",
      days: 10,
      daily_burn_inr: "340.00",
      history_days: 30,
      beyond_horizon: false,
      window_days: 30,
      min_history_days: 7,
      max_days: 365,
    },
    // Per QUALITY since D-547: one balance over one live rate is wrong for every
    // client whose lots were not bought at today's card.
    minutes_left: [
      { voice_tier: "clear", label: "Clear", minutes: 240 },
      { voice_tier: "studio", label: "Studio", minutes: 171 },
    ],
    drawdown: {
      calls_inr: "8400.00",
      ai_assist_inr: "0.00",
      number_rental_inr: "0.00",
      adjustments_inr: "0.00",
      spent_inr: "8400.00",
      added_inr: "12100.00",
      refunded_inr: "0.00",
      expired_inr: "0.00",
    },
    ...over,
  };
}

const page = <DashboardPage params={Promise.resolve({ slug: "acme" })} />;

/**
 * EVERY read the screen makes, answered. An unanswered route is not a neutral default:
 * the harness throws, the app renders a transport-failure `role="alert"`, and a test
 * asserting on "the" alert then passes or fails on which of two failures resolved first.
 * The attention queue and the knowledge-gaps card were both missing here, so every test
 * in this file rendered two failures it was not about. `setup.ts` now fails any test that
 * leaves a read unanswered; the fixture test below also pins that none of them alerts.
 */
/** `GET /v1/go-live` for an account owed no guide: it has not paid (D-859). */
const NOT_OWED_GUIDE = {
  due: false,
  owed_at: null,
  finished_at: null,
  dismissed_at: null,
  current: "verify",
  verify: "todo",
  number: "locked",
  numbers: 0,
  switch_on: "todo",
  live_agents: 0,
};

/** "Needs you" once the account is set up, folded to one line on a phone; open it. */
async function openNextSteps(root: Pick<typeof screen, "findByRole"> = screen): Promise<HTMLElement> {
  const section = (await root.findByRole("heading", { name: /^(Next steps|Needs you)$/ })).closest("section") as HTMLElement;
  const show = within(section).queryByRole("button", { name: "Show" });
  if (show) fireEvent.click(show);
  return section;
}

function routes(over: Record<string, unknown> = {}) {
  return {
    "/v1/me": ME,
    ...NO_FORWARDING_ROUTES,
    "/v1/dashboard": EMPTY_DASHBOARD,
    // No charts pinned from the assistant (D-934): the section renders nothing.
    "/v1/copilot/pins": { pins: [], max_pins: 12 },
    // Pip has noticed nothing (D-936): its notes render nothing.
    "/v1/copilot/notes": { notes: [], unread: 0 },
    // An account that has not paid is owed no go-live guide (D-859).
    "/v1/go-live": NOT_OWED_GUIDE,
    // A first run put aside: the dashboard neither sends the owner on nor hides the checklist.
    "/v1/first-run": {
      due: false,
      jobs: [],
      questions: { status: "idle", items: [], disclosure: null },
      build: { status: "idle", steps: [], disclosure: null, builds_left: 3 },
    },
    "/v1/usage": USAGE,
    "/v1/billing/wallet": wallet(),
    "/v1/calls?limit=6": [],
    // The calls on the line now: in the console this is the top bar's read, shared.
    "/v1/calls?status=in_progress&limit=20": [],
    "/v1/agents": [],
    "/v1/lead-stages": PLATFORM_LEAD_STAGES,
    "/v1/agents/stats": [],
    "/v1/campaigns": [],
    "/v1/campaigns/numbers": [],
    "/v1/attention": { counts: {}, items: [], total: 0 },
    "/v1/knowledge-gaps?status=open&limit=20": { items: [], open_count: 0, total: 0 },
    "/v1/business-profile": businessProfileFixture(),
    "/v1/healer/incidents?days=30&limit=20": { open: 0, items: [] },
    "/v1/business-copy": NO_BUSINESS_COPY,
    "/v1/analytics/stats?test_calls=false": stats(),
    "/v1/readiness": NO_READINESS,
    // D-944: the owner's daily summary (already on, so no offer) and rupees per result.
    "/v1/notifications/daily-summary": { enabled: true, email_addresses: 1, whatsapp: false },
    [COST_PER_RESULT_ROUTE]: COST_PER_RESULT,
    ...over,
  };
}


describe("the fixture this file renders against", () => {
  it("answers every read the screen makes, so no test inherits a failure it is not about", async () => {
    const table = routes();
    const { calls, container } = await renderClientPage(page, table);
    // Settled means no skeleton left anywhere: every read has answered or failed.
    await waitFor(() => expect(container.querySelector(".animate-pulse")).toBeNull());
    const unanswered = calls
      .filter((c) => !Object.hasOwn(table, c.path) && !c.path.startsWith("/v1/auth/"))
      .map((c) => `${c.method} ${c.path}`);
    expect(unanswered).toEqual([]);
    expect(container.querySelectorAll('[role="alert"]').length).toBe(0);
  });
});

describe("the home screen ranks the day's work (ux-audit D2)", () => {
  it("opens today's missed calls on today alone, not on every such call ever made", async () => {
    const today = { ist_date: "2026-08-13", total: 4, completed: 1, no_answer: 1, failed: 2, in_flight: 0 };
    await renderClientPage(page, routes({ "/v1/dashboard": { ...EMPTY_DASHBOARD, daily_7d: [...WEEK.slice(0, 6), today] } }));
    const steps = await openNextSteps();
    expect(steps.textContent).toContain("3 missed calls today");
    expect(within(steps).getByRole("link", { name: "See missed calls" }).getAttribute("href")).toBe(
      "/c/acme/calls?status=missed&day=2026-08-13&test_calls=false",
    );
  });

  it("links to Needs attention when something is waiting, with the server's count", async () => {
    const { container } = await renderClientPage(
      page,
      routes({
        "/v1/attention": { counts: { lead_blocked: 3 }, items: [], total: 3 },
      }),
    );
    const steps = await openNextSteps();
    expect(steps.textContent).toContain("3 things need you");
    expect(within(steps).getByRole("link", { name: "Review all" }).getAttribute("href")).toBe("/c/acme/attention");
    // The queue's full list is Needs attention, one tap from the heading.
    expect(within(steps).getByRole("link", { name: "See all" }).getAttribute("href")).toBe("/c/acme/attention");
    expect(container.textContent).toContain("3");
  });

  it("says nothing about the queue on zero, and says it could not check on a failure", async () => {
    // Zero: a banner about nothing is noise.
    const { container } = await renderClientPage(
      page,
      routes({ "/v1/attention": { counts: {}, items: [], total: 0 } }),
    );
    await screen.findByRole("heading", { name: "This week" });
    expect(container.textContent).not.toContain("needs your attention");
    expect(container.textContent).not.toContain("could not check");

    // UNMOUNT BEFORE RENDERING THE SECOND CASE. Testing-library cleans up BETWEEN tests,
    // not within one, so without this the zero-case app stays mounted while the failure
    // case renders beside it — one test holding two whole dashboards. It cost this test
    // four intermittent failures in a single day, in TWO different disguises: a
    // "Found multiple elements" when a document-wide query
    // matched both trees, and a `waitFor` TIMEOUT when the second render had to settle
    // against twice the DOM under a loaded CPU. Both read as flakiness, both passed
    // standalone every time, and both were called contention — by three separate readers,
    // me included — before anyone noticed the test was simply doing twice the work it
    // needed to. The assertions above have already read `container`; nothing below wants
    // it.
    cleanup();

    // Failed: NOT an all-clear. Dropping the banner silently would offer the client
    // neither the action nor a reason for its absence, which is the defect BUILD-LOG
    // §52 exists for (and `surfaceStatesGuard` enforces): failure is a refusal, never
    // an empty state. It names what could not be read and offers the retry.
    const failed = await renderClientPage(
      page,
      routes({
        "/v1/attention": problem(503, { title: "Service unavailable" }),
      }),
    );
    // SCOPED, like the `Try again` assertion below and for its stated reason: the
    // zero-case render above is still mounted, so `screen.findByText` matches BOTH and
    // throws "Found multiple elements". It did — intermittently, four times in one day,
    // once per full-suite run and never standalone, which reads exactly like CPU
    // contention and was misdiagnosed as such three times before somebody read the two
    // queries side by side. The comment six lines down already knew the rule; it just
    // was not applied one line up.
    await within(failed.container).findByRole("heading", { name: "This week" });
    await openNextSteps(within(failed.container));
    expect(failed.container.textContent).toContain(
      "Couldn't check your to-do list",
    );
    // `findAllByRole`, because a transport-level failure banner carries its own "Try
    // again" and the singular query throws on two matches rather than on an absent one —
    // which is how this assertion kept failing for a reason that was never about the page.
    // What it asserts is unchanged: the refusal offers a retry.
    expect(
      (await within(failed.container).findAllByRole("button", { name: "Try again" })).length,
    ).toBeGreaterThan(0);
  });
});

describe("the dashboard renders what the server said, or says it could not", () => {
  it("shows a refusal instead of figures when the dashboard request fails", async () => {
    const { container } = await renderClientPage(
      page,
      routes({
        "/v1/dashboard": problem(503, {
          title: "Service unavailable",
          detail: "We could not read your call history.",
        }),
      }),
    );

    expect(await screen.findByRole("alert")).toBeTruthy();
    // The specific mock figures the design shipped with. If any of them ever appears
    // again, a fallback has crept back in.
    for (const invented of [
      "5,430",
      "3,482",
      "2,317",
      "13.6%",
      "$0.042",
      "286",
    ]) {
      expect(
        container.textContent,
        `invented figure on a failed dashboard: ${invented}`,
      ).not.toContain(invented);
    }
  });

  it("renders a zero as zero rather than substituting a healthier number", async () => {
    const { container } = await renderClientPage(page, routes());

    // A week with no calls is said as none, not drawn as a healthier number.
    const week = (await screen.findByRole("heading", { name: "This week" })).closest("section");
    expect(week?.textContent).toContain("No calls this week");
    expect(container.textContent).not.toContain("5,430");
    expect(container.textContent).toContain("No calls yet");
  });

  it("prints the caller's number and keeps it out of every link target", async () => {
    const PHONE = "+919876543210";
    const call: CallSummary = {
      id: "c1",
      agent_id: "a1",
      campaign: null,
      inbound_line: null,
      agent_name: "Reception",
      direction: "inbound",
      status: "completed",
      caller_e164: PHONE,
      started_at: "2026-08-13T04:30:00Z",
      duration_s: 92,
      outcome_tag: "call_back_booked",
      summary_state: "empty",
      test_call: false,
      sentiment: "positive",
      summary: null,
      lead_id: null,
    };

    const { container } = await renderClientPage(
      page,
      routes({ "/v1/calls?limit=6": [call] }),
    );

    // WAS `not.toContain(RAW)`. D-436 reversed it: the rail exists to be acted on.
    // Printed grouped for reading (`formatPhone`); the E.164 form stays the value.
    expect(await screen.findByText("+91 98765 43210")).toBeTruthy();
    // The half that did NOT change — URLs reach logs, referrers and browser history.
    for (const link of Array.from(container.querySelectorAll("a"))) {
      expect(link.getAttribute("href") ?? "").not.toContain("9876543210");
    }
  });

  it("shows each recent call's summary on one line and, for an owner, what it cost", async () => {
    const call: CallSummary = {
      id: "c2",
      agent_id: "a1",
      campaign: null,
      inbound_line: null,
      agent_name: "Reception",
      direction: "inbound",
      status: "completed",
      caller_e164: "+919876543211",
      started_at: "2026-08-13T04:30:00Z",
      duration_s: 92,
      outcome_tag: "answered",
      summary_state: "ready",
      test_call: false,
      sentiment: "positive",
      summary: "Asked about rice.",
      lead_id: null,
      credits_used_inr: "12.50",
      captured_preview: [
        { label: "What they want", value: "Two kilos of rice" },
        { label: "Preferred time", value: "Saturday" },
      ],
    };

    await renderClientPage(page, routes({ "/v1/calls?limit=6": [call] }));

    // What the call captured is on the call's own page; the row keeps to two lines.
    expect((await screen.findByText("Asked about rice.")).getAttribute("title")).toBe("Asked about rice.");
    expect(screen.queryByText(/Two kilos of rice/)).toBeNull();
    const cost = screen.getByText("₹12.5");
    // Named for a screen reader beside the figure, since the list has no column header.
    expect(cost.previousElementSibling?.textContent).toBe("Cost ");
  });

  it("shows no cost when the server sent no cost, as it does for staff", async () => {
    const call: CallSummary = {
      id: "c3",
      agent_id: "a1",
      campaign: null,
      inbound_line: null,
      agent_name: "Reception",
      direction: "inbound",
      status: "completed",
      caller_e164: "+919876543212",
      started_at: "2026-08-13T04:30:00Z",
      duration_s: 30,
      outcome_tag: "answered",
      summary_state: "empty",
      test_call: false,
      sentiment: null,
      summary: null,
      lead_id: null,
    };

    await renderClientPage(page, routes({ "/v1/calls?limit=6": [call] }));

    expect(await screen.findByText("+91 98765 43212")).toBeTruthy();
    expect(screen.queryByText("Cost")).toBeNull();
  });

  it("says which definition of after-hours produced the number", async () => {
    const { container: guessed } = await renderClientPage(page, routes());
    // Wait for the query to answer before reading the DOM: these screens paint a
    // skeleton first, and an empty container would pass a `not.toContain` for the
    // wrong reason.
    await screen.findByText("Captured after hours");
    expect(guessed.textContent).toContain("Using 9am–9pm");
    // The fix is a button to the hours step of business setup, offered only to a role that
    // may edit it: this reader holds no `org:manage`.
    expect(screen.queryByRole("link", { name: "Add your hours" })).toBeNull();
    cleanup();
    await renderClientPage(page, routes({ "/v1/me": { ...ME, permissions: [...ME.permissions, "org:manage"] } }));
    expect((await screen.findByRole("link", { name: "Add your hours" })).getAttribute("href")).toBe(
      "/c/acme/settings/business?mode=steps&step=hours",
    );
    cleanup();

    const { container: measured } = await renderClientPage(
      page,
      routes({
        "/v1/dashboard": {
          ...EMPTY_DASHBOARD,
          after_hours_basis: "business_hours",
        },
      }),
    );
    await screen.findByText("Using your opening hours");
    expect(measured.textContent).toContain("Using your opening hours");
    expect(measured.textContent).not.toContain("Add your hours");
  });

  it("draws one column per IST day the API sent, silent days included", async () => {
    const { container } = await renderClientPage(
      page,
      routes({ "/v1/dashboard": { ...EMPTY_DASHBOARD, daily_7d: WEEK } }),
    );
    await screen.findByRole("heading", { name: "Calls each day" });

    // Seven labels, including the two days nothing happened: a silent day is a fact
    // about that day, and dropping it would slide the week and misdate every bar.
    for (const label of [
      "7 Aug",
      "8 Aug",
      "9 Aug",
      "10 Aug",
      "11 Aug",
      "12 Aug",
      "13 Aug",
    ]) {
      expect(container.textContent, `missing day label ${label}`).toContain(
        label,
      );
    }

    // The date label is read out of the API's string, never through `new Date(...)`:
    // parsing "2026-08-13" gives midnight UTC, which renders as 12 Aug for a reader in
    // IST — the previous day's label over the correct day's bar.
    expect(container.textContent).not.toContain("6 Aug");
  });

  it("prints rupees from the string the API sent, without going through a float", async () => {
    const { container } = await renderClientPage(page, routes());
    await screen.findByText("Spend this month");
    // The RETAINER PLUS the extra minutes: ₹4,999.00 + ₹10,159.00. The tile used to print
    // `overage_cost_inr` alone under the word "spend", which was a fraction of the month
    // wearing the label of the whole of it.
    //
    // `Number("10159.00")` formats as 10,158.999999999998 on some paths; the exact
    // grouped string is the assertion, and the currency is INR, not the design's "$".
    expect(container.textContent).toContain("₹15,158");
    expect(container.textContent).not.toContain("$");
  });

  /**
   * THE MODEL UPGRADE IS PART OF WHAT THIS MONTH COST (D-455), ON THE HOME SCREEN TOO.
   *
   * The sharp case is an account INSIDE its minute allowance: `overage_cost_inr` is
   * ₹0.00, so the tile as it stood said "Spend this month ₹0.00" while the invoice
   * carried an "AI model upgrade" line for the dearer model the client had chosen. The
   * fixture is exactly that shape, and the figure asserted is the retainer plus the
   * surcharge with no overage in it at all.
   */
  it("includes the model surcharge for an account inside its allowance", async () => {
    const { container } = await renderClientPage(
      page,
      routes({
        "/v1/usage": {
          ...USAGE,
          overage_minutes: "0",
          overage_cost_inr: "0.00",
          llm_surcharge_rate_inr: "1.5000",
          llm_surcharge_minutes: "120.50",
          llm_surcharge_inr: "180.75",
          llm_surcharge_tiers: ["Plus"],
          // ₹4,999.00 retainer + ₹180.75 upgrade, and NO overage — the whole point of
          // this case is that the total is neither ₹0.00 nor the retainer alone.
          month_charges_inr: "5179.75",
        },
      }),
    );

    await screen.findByText("Spend this month");
    // ₹4,999.00 retainer + ₹180.75 upgrade. Never ₹4,999.00, and never ₹0.00.
    expect(container.textContent).toContain("₹5,179.8");
  });
});

/**
 * "Spend this month" — the one tile on this screen fed by a SECOND query, and the one
 * that had no ladder of its own.
 *
 * `formatINR(usage.data?.overage_cost_inr)` returns "—" for undefined, which is honest
 * for a moment and a lie forever: on a failed `/v1/usage` the money tile sat at "—" with
 * no skeleton, no notice and no way to retry, so an owner could not tell "nothing billed
 * yet" from "we could not read it". §52's first two clauses, on the tile that decides
 * whether somebody rings us about their bill.
 */
describe("a held number (D-860)", () => {
  const held = (release_at: string | null) => ({
    id: "number-held",
    e164: "+918012345671",
    series: "standard",
    dlt_status: "pending",
    supplied_by_us: true,
    answerable: false,
    agent_id: null,
    direction: "both",
    held: true,
    release_at,
  });

  it("leads with calls stopped and the IST release day, with credit the one action", async () => {
    await renderClientPage(page, routes({ "/v1/campaigns/numbers": [held("2026-11-06T18:30:00Z")] }));
    expect(await screen.findByText("Calls stopped. Add credit to keep your number.")).toBeTruthy();
    expect(screen.getByText("Released on Saturday, 7 November.")).toBeTruthy();
    expect(screen.getByText("Once released, we can't get it back.")).toBeTruthy();
    const links = screen.getAllByRole("link", { name: "Add credit" });
    expect(links.some((link) => link.getAttribute("href")?.endsWith("/billing?tab=credits"))).toBe(true);
  });

  it("names the earliest day when several numbers are held", async () => {
    await renderClientPage(
      page,
      routes({
        "/v1/campaigns/numbers": [
          { ...held("2026-11-09T18:30:00Z"), id: "n2" },
          held("2026-11-06T18:30:00Z"),
        ],
      }),
    );
    expect(await screen.findByText("Calls stopped. Add credit to keep your numbers.")).toBeTruthy();
    expect(screen.getByText("The first is released on Saturday, 7 November.")).toBeTruthy();
  });

  it("says it could not check, rather than nothing, when the numbers do not load", async () => {
    await renderClientPage(page, routes({ "/v1/campaigns/numbers": problem(503) }));
    expect(
      await screen.findByText("Couldn't check your numbers"),
    ).toBeTruthy();
  });

  it("says it could not check the calls on now, rather than that nobody is on one", async () => {
    await renderClientPage(page, routes({ "/v1/calls?status=in_progress&limit=20": problem(503) }));
    expect(await screen.findByText("Couldn't check which calls are on now")).toBeTruthy();
    expect(screen.queryByText(/on now\.$/)).toBeNull();
  });

  it("says nothing when no number is held", async () => {
    await renderClientPage(page, routes());
    expect(screen.queryByText(/^Calls stopped\./)).toBeNull();
  });
});

describe("the money tile says which kind of nothing it is showing", () => {
  it("refuses, rather than sitting on a dash, when the usage read fails", async () => {
    const { container } = await renderClientPage(
      page,
      routes({
        "/v1/usage": problem(503, {
          title: "Service unavailable",
          detail: "We could not read your usage.",
        }),
      }),
    );

    // The refusal is PRESENT, retryable, and IN THE TILE — "no rupee figure" is also
    // true of a blank card, and an alert somewhere else on the page is not this tile
    // explaining itself. Awaited on the ALERT rather than on the tile heading, which is
    // on screen during the loading branch as well.
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("We could not read your usage");
    const tile = alert.closest("section");
    expect(tile?.querySelector("h3")?.textContent).toBe("Spend this month");
    // SCOPED TO THIS TILE, not to the page: the calling-credit tile beside it is a
    // different read that succeeded, and its balance is not this tile's failure.
    expect(tile?.textContent).not.toContain("₹");
    // The rest of the screen is unaffected: this tile's failure is not the page's.
    expect(container.textContent).toContain("This week");
  });

  it("shows a skeleton, not a dash, while the usage read is in flight", async () => {
    await renderClientPage(page, routes({ "/v1/usage": stillLoading() }));

    // Scoped to the tile: this page has other skeletons, and a page-level count would
    // pass on any one of them.
    const tile = (await screen.findByText("Spend this month")).closest(
      "section",
    );
    expect(
      tile!.querySelectorAll(".animate-pulse").length,
      "no skeleton in the Spend tile while /v1/usage is in flight",
    ).toBeGreaterThan(0);
    // Scoped for the same reason as the refusal above: a rupee figure elsewhere on the
    // page belongs to a read that answered.
    expect(tile!.textContent).not.toContain("₹");
  });

  it("says it is loading, and not only draws it", async () => {
    // §52's first clause has an audience the pixels do not reach. `Skeleton` rendered
    // `<div aria-hidden>` of pulsing bars and nothing else, so across ~96 sites a
    // screen-reader user got SILENCE during every load — and silence and "there is
    // nothing here" are the same thing in that modality. `tests/a11y.ts:42` says out loud
    // that the axe sweep cannot see this: axe checks markup that exists, not an
    // announcement that never happens, so it is asserted here.
    await renderClientPage(page, routes({ "/v1/usage": stillLoading() }));

    const tile = (await screen.findByText("Spend this month")).closest(
      "section",
    )!;
    const live = tile.querySelector('[role="status"]');
    expect(
      live,
      "the skeleton is not a live region, so nothing is announced",
    ).not.toBeNull();
    expect(live!.getAttribute("aria-live")).toBe("polite");
    expect(live!.textContent).toContain("Loading");
    // …and the bars stay out of the accessibility tree: they are the drawing of that
    // sentence, and reading them out is an announcement of nothing, per row.
    expect(
      tile.querySelector(".animate-pulse")!.closest("[aria-hidden]"),
    ).not.toBeNull();
  });

  /**
   * THE PAUSED QUERY — the state that is neither loading nor failed.
   *
   * TanStack does not start a fetch it believes cannot succeed: with the default
   * `networkMode: "online"` it parks the query (`fetchStatus: "paused"`), so
   * `isLoading` — which is `isPending && isFetching` — is FALSE, `error` is null and
   * `data` is undefined. A two-armed ladder therefore walks past both arms into its data
   * branch with nothing in it. `browserOffline()` flips the library's own switch rather
   * than mocking anything, so this is the branch a dropped connection actually produces.
   */
  it("states nothing about the business over a read the browser never made", async () => {
    browserOffline();
    const { container } = await renderClientPage(page, routes());

    // Neither empty state, and no tile pretending to a figure.
    expect(container.textContent).not.toContain("No call history yet");
    expect(container.textContent).not.toContain("No calls yet");
    expect(container.textContent).toContain("If it keeps happening, contact us.");
  });
});

/**
 * CALLING CREDIT ON THE HOME SCREEN.
 *
 * The dashboard showed what the month has COST and nothing about what is left to spend,
 * which was the right pair while every account was invoiced against a retainer and no
 * balance could stop anything. Prepaid is now what an account gets unless an operator
 * deliberately says otherwise, so the number that decides whether the product works
 * tomorrow belongs on the screen a client opens first — and the first they hear of an
 * empty wallet must not be a campaign that did not go out.
 */
describe("the calling credit tile", () => {
  it("shows the balance the server sent, with somewhere to act on it", async () => {
    await renderClientPage(page, routes());

    const tile = (await screen.findByText("Calling credit left")).parentElement;
    expect(tile?.textContent).toContain("₹3,400");
    const link = within(tile as HTMLElement).getByRole("link");
    expect(link.getAttribute("href")).toContain("/c/acme/billing?tab=credits");
  });

  it("says what stopped and what did not when the wallet is empty", async () => {
    await renderClientPage(
      page,
      routes({
        "/v1/billing/wallet": wallet({
          balance_inr: "0.00",
          is_low: true,
          outbound_stopped: true,
          minutes_left: [
            { voice_tier: "clear", label: "Clear", minutes: 0 },
            { voice_tier: "studio", label: "Studio", minutes: 1 },
          ],
        }),
      }),
    );

    const tile = (await screen.findByText("Calling credit left")).parentElement;
    // NEVER THE FIGURE ALONE. "₹0.00" on a dashboard is a number a skimming owner reads
    // past; "calls have stopped" is not — and since D-551 the INCOMING half travels with
    // it, because a client who does not know their phone has gone quiet loses a day.
    expect(tile?.textContent).toContain("Calls in and out stopped");
    expect(within(tile as HTMLElement).getByRole("link", { name: "Add credit" })).toBeTruthy();
    expect(tile?.textContent).not.toContain("still get through");
  });

  it("never calls a wallet with no minutes left healthy (L3-15)", async () => {
    await renderClientPage(
      page,
      routes({
        "/v1/billing/wallet": wallet({
          balance_inr: "5000.00",
          is_low: false,
          outbound_stopped: false,
          minutes_left: [{ voice_tier: "clear", label: "Clear", minutes: 0 }],
        }),
      }),
    );
    const tile = (await screen.findByText("Calling credit left")).parentElement;
    expect(tile?.textContent).toContain("No minutes left");
    expect(tile?.textContent).not.toContain("Healthy");
    expect(tile?.textContent).toContain("Running low");
  });

  it("shows an invoiced account no balance at all", async () => {
    const { container } = await renderClientPage(
      page,
      routes({
        "/v1/billing/wallet": wallet({ prepaid: false, minutes_left: null }),
      }),
    );

    await screen.findByRole("heading", { name: "This week" });
    // A tenant with no wallet is not a tenant whose wallet is empty. A zero here would be
    // the same false alarm the credit screen refuses to raise.
    expect(container.textContent).not.toContain("Calling credit left");
  });

  it("says calls are on us until the trial ends instead of warning about a low balance", async () => {
    /* The founder's screenshot (7 Oct 2026): a trial running, ₹0.00 in the wallet, and the
       tile said "Running low — top up before outgoing calls stop" — false, because during
       a trial an empty wallet stops nothing (D-536). */
    await renderClientPage(
      page,
      routes({
        "/v1/billing/wallet": wallet({
          balance_inr: "0.00",
          is_low: true,
          outbound_stopped: false,
          minutes_left: null,
          trial: activeTrialBlock(),
        }),
      }),
    );

    const tile = (await screen.findByText("Calling credit left")).parentElement;
    expect(tile?.textContent).toContain(
      "Free trial until 10 Oct, 10:58 pm IST",
    );
    expect(tile?.textContent).not.toContain("Running low");
    expect(tile?.textContent).not.toContain("stopped");
  });

  it("asks for a top-up on the last day of the trial", async () => {
    const endsAt = new Date(Date.now() + 5 * 3_600_000).toISOString();
    await renderClientPage(
      page,
      routes({
        "/v1/billing/wallet": wallet({
          balance_inr: "0.00",
          is_low: true,
          minutes_left: null,
          trial: activeTrialBlock({ days_remaining: 1, ends_at: endsAt }),
        }),
      }),
    );

    const tile = (await screen.findByText("Calling credit left")).parentElement;
    expect(tile?.textContent).toMatch(/Trial: (5|6) hours left\. Add credit/);
    expect(within(tile as HTMLElement).getByRole("link", { name: /Add credit/ })).toBeTruthy();
  });

  it("says this month's calling is free during a trial, and what it was worth", async () => {
    await renderClientPage(
      page,
      routes({
        "/v1/usage": {
          ...USAGE,
          month_charges_inr: "0.00",
          trial: { active: true, days_remaining: 3, ends_at: "2026-10-10T17:28:00Z" },
          trial_absorbed_inr: "602.50",
        },
      }),
    );

    // Read again each time: the loading row is replaced once the spend lands.
    await waitFor(() => {
      const tile = screen.getByText("Spend this month").parentElement;
      expect(tile?.textContent).toContain("₹0");
      expect(tile?.textContent).toContain("120.5 min free in trial (worth ₹602.5)");
    });
  });

  it("refuses rather than printing a dash when the balance cannot be read", async () => {
    const { container } = await renderClientPage(
      page,
      routes({
        "/v1/billing/wallet": problem(503, {
          title: "Service unavailable",
          detail: "We could not read your balance just now.",
        }),
      }),
    );

    await screen.findByText("We could not read your balance just now.");
    // A failed read is not an empty wallet, and it is certainly not a stopped account.
    expect(container.textContent).not.toContain("Outgoing calls have stopped");
  });
});

describe("this week", () => {
  /** An owner: may add credit, create agents and run campaigns. */
  const OWNER: Me = { ...ME, permissions: ["calls:read", "leads:read", "org:manage", "leads:dispatch"] };

  async function recap(over: Record<string, unknown>) {
    await renderClientPage(page, routes({ "/v1/me": OWNER, ...over }));
    const heading = await screen.findByRole("heading", { name: "This week" });
    const card = heading.closest("section") as HTMLElement;
    return card;
  }

  /** The page top's buttons, the filled one first (it is drawn last, at the page's edge). */
  async function actions(card: HTMLElement) {
    const top = card.ownerDocument.querySelector('[data-slot="page-top"]') as HTMLElement;
    // `/v1/me` answers after the dashboard, so wait for the permission-gated buttons.
    await waitFor(() => expect(within(top).queryAllByRole("link").length).toBeGreaterThan(0));
    const shown = within(top)
      .getAllByRole("link")
      .map((link) => ({ name: link.textContent, primary: link.className.includes("bg-action") }));
    expect(shown.slice(0, -1).every((action) => !action.primary)).toBe(true);
    return [...shown.filter((action) => action.primary), ...shown.filter((action) => !action.primary)];
  }

  /** One figure of the band: its label's parent holds the value, the change and the hint. */
  async function figure(card: HTMLElement, label: string) {
    return ((await within(card).findByText(label)).parentElement?.textContent ?? "").replace(/\s+/g, " ");
  }

  const BUSY_WEEK = {
    ...EMPTY_DASHBOARD,
    calls_today: 4,
    calls_7d: 29,
    calls_prev_7d: 17,
    calls_connected_7d: 20,
    calls_not_connected_7d: 7,
    leads_new_7d: 6,
    leads_new_prev_7d: 2,
    avg_duration_s_7d: 94,
    daily_7d: WEEK,
  };

  it("reads a busy week as the page's one block of figures, each against the week before", async () => {
    const card = await recap({
      "/v1/dashboard": BUSY_WEEK,
      "/v1/analytics/stats?test_calls=false": stats({
        calls: { value: "29", previous: "17", change_pct: "70.6" },
        answer_rate_pct: { value: "69.0", previous: "64.5" },
        leads: { value: "6", previous: "2", change_pct: "200.0" },
        avg_duration_s: { value: "94", previous: "120", change_pct: "-21.7" },
      }),
      "/v1/agents": [agentRow()],
      "/v1/campaigns": [{ id: "c1", name: "Recall", status: "completed" }],
    });
    expect(await figure(card, "Calls")).toContain("29↑ +70.6% vs the previous 7 days");
    // A rate moves in points, not as a percentage of a percentage.
    expect(await figure(card, "Answer rate")).toContain("69%↑ +4.5 points");
    // An unjudged business reads its interested callers, never "leads" (lane D `leadWords`).
    expect(await figure(card, "Interested callers")).toContain("6↑ +200%");
    expect(await figure(card, "Average call length")).toContain("1:34↓ −21.7%");
    // Nothing urgent: the week's calls lead; an inbound agent cannot dial, so no campaign.
    expect(await actions(card)).toEqual([
      { name: "See calls", primary: true },
      { name: "Add credit", primary: false },
      { name: "Add an agent", primary: false },
    ]);
  });

  it("does not invent a comparison in a first week", async () => {
    const card = await recap({
      "/v1/dashboard": { ...EMPTY_DASHBOARD, calls_7d: 8, calls_connected_7d: 8 },
      "/v1/analytics/stats?test_calls=false": stats({ calls: { value: "8", previous: "0", change_pct: null } }),
      "/v1/agents": [agentRow()],
    });
    expect(await figure(card, "Calls")).toContain("None in the previous 7 days");
    expect(card.textContent).not.toContain("vs the previous 7 days");
  });

  it("says the figures could not load rather than showing zeros", async () => {
    const card = await recap({
      "/v1/dashboard": BUSY_WEEK,
      "/v1/analytics/stats?test_calls=false": problem(503, { title: "Service unavailable" }),
      "/v1/agents": [agentRow()],
    });
    await within(card).findByRole("alert");
    expect(within(card).queryByText("Calls")).toBeNull();
  });

  it("says a quiet week in a few chips instead of a row of zeroes", async () => {
    const card = await recap({
      "/v1/dashboard": { ...EMPTY_DASHBOARD, calls_prev_7d: 5 },
      "/v1/agents": [agentRow()],
    });
    expect(card.textContent).toContain("No calls this week");
    expect(card.textContent).toContain("5 calls last week");
    expect(within(card).queryByText("Connected")).toBeNull();
    // Nothing calls for an action, so nothing is filled.
    expect(await actions(card)).toEqual([
      { name: "Add credit", primary: false },
      { name: "Add an agent", primary: false },
    ]);
  });

  it("leads with creating an agent when there is none", async () => {
    const card = await recap({ "/v1/agents": [] });
    expect(card.textContent).toContain("No agent yet");
    const buttons = await actions(card);
    // Not filled here: while the account is being set up the filled button is the first step's.
    expect(buttons).toContainEqual({ name: "Meet your agent", primary: false });
    expect(buttons.every((button) => !button.primary)).toBe(true);
    expect(within(await openNextSteps()).getByRole("link", { name: /Build my agent/ }).className).toContain("bg-action");
    expect(buttons.map((b) => b.name)).not.toContain("Open campaigns");
  });

  it("invites an owner with no agent to meet their first one (D-855)", async () => {
    await recap({ "/v1/agents": [] });
    const steps = await openNextSteps();
    expect(steps.textContent).toContain("Meet your agent");
    expect(within(steps).getByRole("link", { name: /Build my agent/ }).getAttribute("href")).toBe("/c/acme/agents/first");
  });

  it("offers a first run already begun before any setup list", async () => {
    await recap({
      "/v1/agents": [],
      "/v1/first-run": {
        due: true,
        jobs: ["answer_calls"],
        questions: { status: "idle", items: [], disclosure: null },
        build: { status: "idle", steps: [], disclosure: null, builds_left: 3 },
      },
    });
    const steps = await openNextSteps();
    expect((await within(steps).findByRole("link", { name: /Continue/ })).getAttribute("href")).toBe("/c/acme/agents/first");
    expect(screen.queryByText(/Finish your business details/)).toBeNull();
  });

  it("leads with the agent when none is switched on", async () => {
    const card = await recap({
      "/v1/agents": [agentRow({ status: "paused" })],
    });
    const buttons = await actions(card);
    expect(buttons[0]).toEqual({ name: "Open agent", primary: true });
    expect(screen.getAllByRole("link", { name: "Open agent" })[0]!.getAttribute("href")).toContain(
      "/agents/agent-1",
    );
  });

  it("leads with starting a campaign when an agent can dial and there is no campaign yet", async () => {
    const card = await recap({
      "/v1/agents": [agentRow({ direction: "outbound" })],
      "/v1/campaigns": [],
      "/v1/campaigns/numbers": [],
    });
    expect((await actions(card))[0]).toEqual({ name: "Start a campaign", primary: true });
  });

  it("leads with credit when calls have stopped", async () => {
    const card = await recap({
      "/v1/agents": [agentRow({ direction: "outbound" })],
      "/v1/billing/wallet": wallet({ is_low: true, outbound_stopped: true }),
    });
    expect((await actions(card))[0]).toEqual({ name: "Add credit", primary: true });
  });

  it("on a test-calls trial leads with credit and offers no campaign, which could not launch", async () => {
    const card = await recap({
      "/v1/agents": [agentRow({ direction: "outbound" })],
      "/v1/billing/wallet": wallet({
        balance_inr: "0.00",
        minutes_left: null,
        trial: activeTrialBlock({ test_calls_only: true }),
      }),
    });
    const buttons = await actions(card);
    expect(buttons[0]).toEqual({ name: "Add credit", primary: true });
    expect(buttons.map((b) => b.name)).not.toContain("Start a campaign");
  });

  it("never asks for or shows this month's spend to someone without billing", async () => {
    const { calls } = await renderClientPage(
      page,
      routes({ "/v1/me": { ...ME, role: "staff", permissions: ["calls:read", "leads:read"] } }),
    );
    await screen.findByText("Captured after hours");
    expect(screen.queryByText("Spend this month")).toBeNull();
    expect(calls.some((c) => c.path === "/v1/usage")).toBe(false);
  });

  it("offers staff only what their role may do", async () => {
    await renderClientPage(
      page,
      routes({
        "/v1/dashboard": { ...EMPTY_DASHBOARD, calls_7d: 3, calls_connected_7d: 3 },
        "/v1/agents": [agentRow({ direction: "outbound" })],
      }),
    );
    const card = (await screen.findByRole("heading", { name: "This week" })).closest("section") as HTMLElement;
    const buttons = await actions(card);
    expect(buttons.map((b) => b.name)).toEqual(["See calls"]);
  });
});

/** Finding 15: one vocabulary for an agent's state, the roster's and the agent page's. */
describe("your agents", () => {
  const agentsCard = async () =>
    (await screen.findByRole("heading", { name: "Agents now" })).closest("section") as HTMLElement;

  it("says each agent's state in the roster's words, with a way to it", async () => {
    await renderClientPage(
      page,
      routes({
        "/v1/agents": [
          agentRow(),
          agentRow({ id: "agent-2", name: "Sales", status: "paused" }),
          agentRow({ id: "agent-3", name: "Follow-ups", status: "draft", published: false }),
        ],
      }),
    );
    const card = await agentsCard();
    const row = (name: string) => within(card).getByRole("link", { name }).closest("li") as HTMLElement;
    expect(row("Reception").textContent).toContain("Live");
    expect(row("Sales").textContent).toContain("Ready, not taking calls");
    expect(row("Follow-ups").textContent).toContain("Being set up");
    expect(within(card).getByRole("link", { name: "Reception" }).getAttribute("href")).toContain("/agents/agent-1");
  });

  it("says a switched-off agent is on for test calls during a trial, from the dashboard's own read", async () => {
    const { calls } = await renderClientPage(
      page,
      routes({
        "/v1/dashboard": {
          ...EMPTY_DASHBOARD,
          trial: {
            on_trial: true,
            status: "active",
            ends_at: "2026-10-20T17:28:00Z",
            days_remaining: 3,
            free_minutes: 30,
            minutes_used: 4,
            minutes_left: 26,
            calls_today: 0,
            daily_cap: 10,
            max_call_seconds: 180,
            pledge_accepted: true,
            can_call: true,
            blocked_reason: null,
          },
        },
        "/v1/agents": [agentRow({ status: "paused" })],
      }),
    );
    expect((await agentsCard()).textContent).toContain("On for test calls");
    expect(calls.some((call) => call.path === "/v1/trial")).toBe(false);
  });
});

/** Finding 24: the dashboard says how many questions went unanswered and where to teach them. */
describe("unanswered questions", () => {
  const GAP = {
    id: "gap-1",
    agent_id: "agent-1",
    agent_name: "Reception",
    topic_key: "pricing",
    topic_label: "Pricing",
    status: "open",
    signal: "dont_know",
    occurrence_count: 3,
    call_count: 2,
    example_question: "How much is it?",
    example_answer: "I don't know.",
    first_seen_at: "2026-10-20T04:30:00Z",
    last_seen_at: "2026-10-22T04:30:00Z",
  };
  const needsYou = async () =>
    await openNextSteps();

  it("counts one agent's open questions and links to its Training tab", async () => {
    await renderClientPage(
      page,
      routes({
        "/v1/knowledge-gaps?status=open&limit=20": { items: [GAP, { ...GAP, id: "gap-2" }], open_count: 2, total: 2 },
      }),
    );
    const card = await needsYou();
    expect(card.textContent).toContain("2 questions not answered");
    // One topic: the list opens on that question, never on a blank page (D-893).
    expect(within(card).getByRole("link", { name: "Teach answers" }).getAttribute("href")).toBe(
      "/c/acme/agents/agent-1?section=training&question=pricing",
    );
  });

  it("opens the questions view of Knowledge when several agents asked several things", async () => {
    await renderClientPage(
      page,
      routes({
        "/v1/knowledge-gaps?status=open&limit=20": {
          items: [GAP, { ...GAP, id: "gap-2", agent_id: "agent-2", topic_key: "delivery" }],
          open_count: 2,
          total: 2,
        },
      }),
    );
    const card = await needsYou();
    expect(within(card).getByRole("link", { name: "Teach answers" }).getAttribute("href")).toBe(
      "/c/acme/knowledge?tab=questions",
    );
  });

  it("links to Knowledge when several agents struggled", async () => {
    await renderClientPage(
      page,
      routes({
        "/v1/knowledge-gaps?status=open&limit=20": {
          items: [GAP, { ...GAP, id: "gap-2", agent_id: "agent-2" }],
          open_count: 2,
          total: 2,
        },
      }),
    );
    const card = await needsYou();
    expect(within(card).getByRole("link", { name: "Teach answers" }).getAttribute("href")).toBe(
      "/c/acme/knowledge?question=pricing",
    );
  });

  it("says it could not check, with a retry, when the read fails", async () => {
    await renderClientPage(
      page,
      routes({ "/v1/knowledge-gaps?status=open&limit=20": problem(503, { title: "Service unavailable" }) }),
    );
    const card = await needsYou();
    expect(card.textContent).toContain("Couldn't check unanswered questions");
    expect(within(card).getByRole("button", { name: "Try again" })).toBeTruthy();
    expect(card.textContent).not.toContain("All clear. Nothing needs you.");
  });
});

/**
 * ONE PAINT (D-787). The trial card comes with the dashboard read, and the notices above
 * the figures start their reads with it instead of after it, so nothing arrives a round
 * trip late and pushes the page down.
 */
describe("a new owner is sent to meet their agent before the dashboard shows", () => {
  const OWNER: Me = { ...ME, permissions: ["calls:read", "leads:read", "org:manage"] };
  const UNSTARTED = {
    due: true,
    jobs: [],
    questions: { status: "idle", items: [], disclosure: null },
    build: { status: "idle", steps: [], disclosure: null, builds_left: 3 },
  };

  it("never paints the dashboard for an owner whose first run is unstarted", async () => {
    const { calls } = await renderClientPage(
      page,
      routes({ "/v1/me": OWNER, "/v1/agents": [], "/v1/first-run": UNSTARTED }),
    );
    // Every read the decision rests on has answered...
    await waitFor(() => expect(calls.some((call) => call.path === "/v1/first-run")).toBe(true));
    await waitFor(() => expect(calls.some((call) => call.path === "/v1/dashboard")).toBe(true));
    await new Promise((resolve) => setTimeout(resolve, 50));
    // ...and the dashboard still did not show while the redirect is on its way.
    expect(screen.queryByRole("heading", { name: "This week" })).toBeNull();
  });

  it("shows the dashboard once the first run is put aside", async () => {
    await renderClientPage(
      page,
      routes({ "/v1/me": OWNER, "/v1/agents": [], "/v1/first-run": { ...UNSTARTED, due: false } }),
    );
    expect(await screen.findByRole("heading", { name: "This week" })).toBeTruthy();
  });
});

describe("the dashboard arrives in one paint", () => {
  const TRIAL = {
    on_trial: true,
    status: "active",
    ends_at: "2026-10-20T17:28:00Z",
    days_remaining: 3,
    free_minutes: 30,
    minutes_used: 4,
    minutes_left: 26,
    calls_today: 2,
    daily_cap: 10,
    max_call_seconds: 180,
    pledge_accepted: true,
    can_call: true,
    blocked_reason: null,
  };

  it("renders the trial card from the dashboard read, with no read of its own", async () => {
    const { calls } = await renderClientPage(
      page,
      routes({
        "/v1/dashboard": { ...EMPTY_DASHBOARD, trial: TRIAL },
        "/v1/billing/wallet": wallet({ trial: activeTrialBlock({ test_calls_only: true }) }),
      }),
    );
    await screen.findByRole("heading", { name: "This week" });
    expect(screen.getByText("Your free trial")).toBeTruthy();
    expect(screen.getByText("26 of 30 minutes left")).toBeTruthy();
    expect(calls.some((call) => call.path === "/v1/trial")).toBe(false);
  });

  it("shows no trial card for an account that is not on one", async () => {
    const { container } = await renderClientPage(
      page,
      routes({ "/v1/dashboard": { ...EMPTY_DASHBOARD, trial: { on_trial: false } } }),
    );
    await screen.findByRole("heading", { name: "This week" });
    expect(container.textContent).not.toContain("Your free trial");
  });

  it("asks for the notices with the dashboard, not after it", async () => {
    const { calls } = await renderClientPage(page, routes({ "/v1/dashboard": stillLoading() }));
    const asked = new Set(calls.map((call) => call.path));
    for (const path of [
      "/v1/healer/incidents?days=30&limit=20",
      "/v1/business-profile",
      "/v1/forwarding",
      "/v1/knowledge-gaps?status=open&limit=20",
    ]) {
      expect(asked.has(path), path).toBe(true);
    }
  });

  it("holds the skeleton until the notices above the figures are known", async () => {
    const { calls, container } = await renderClientPage(
      page,
      routes({ "/v1/business-profile": stillLoading() }),
    );
    await waitFor(() => expect(calls.some((call) => call.path === "/v1/dashboard")).toBe(true));
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.queryByRole("heading", { name: "This week" })).toBeNull();
    expect(container.querySelector(".animate-pulse")).not.toBeNull();
  });
});

describe("proof on the home screen (D-944)", () => {
  const OWNER_WITH_BILLING: Me = { ...ME, permissions: [...ME.permissions, "org:manage", "billing:read"] };

  it("shows the owner the rupees per lead from the server's string", async () => {
    await renderClientPage(page, routes({ "/v1/me": OWNER_WITH_BILLING }));
    expect(await screen.findByText("Cost per lead, 7 days")).toBeTruthy();
    // The label also heads the loading row, so wait for the figure itself.
    expect(await screen.findByText("₹30")).toBeTruthy();
    expect(screen.getByRole("link", { name: /4 leads for ₹120/ }).getAttribute("href")).toBe(
      "/c/acme/billing?tab=usage",
    );
  });

  it("leaves no endless skeleton when the answer has no 7-day window", async () => {
    const { calls } = await renderClientPage(
      page,
      routes({
        "/v1/me": OWNER_WITH_BILLING,
        [COST_PER_RESULT_ROUTE]: {
          ...COST_PER_RESULT,
          windows: COST_PER_RESULT.windows.filter((w) => w.days !== 7),
        },
      }),
    );
    await screen.findByText("Captured after hours");
    await waitFor(() => expect(calls.some((c) => c.path === "/v1/analytics/cost-per-result")).toBe(true));
    await waitFor(() => expect(screen.queryByText("Working out what each result cost")).toBeNull());
    expect(screen.queryByText("Cost per lead, 7 days")).toBeNull();
  });

  it("never asks for spend figures without billing:read", async () => {
    const { calls } = await renderClientPage(
      page,
      routes({ "/v1/me": { ...ME, permissions: ["calls:read", "leads:read"] } }),
    );
    await screen.findByText("Captured after hours");
    expect(calls.some((c) => c.path === "/v1/analytics/cost-per-result")).toBe(false);
    expect(screen.queryByText("Cost per lead, 7 days")).toBeNull();
  });

  it("offers the daily summary to an owner who has it off, with one button that turns it on", async () => {
    const { calls } = await renderClientPage(
      page,
      routes({
        "/v1/me": OWNER_WITH_BILLING,
        "/v1/notifications/daily-summary": { enabled: false, email_addresses: 1, whatsapp: false },
        "PUT /v1/notifications/daily-summary": { enabled: true, email_addresses: 1, whatsapp: false },
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Send me a daily summary" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    expect(JSON.parse(calls.find((c) => c.method === "PUT")?.body ?? "{}")).toEqual({ enabled: true });
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Send me a daily summary" })).toBeNull(),
    );
  });
});

/**
 * ONE RANKED LIST OF NEXT STEPS. The first agent, going live, the business's facts, the
 * queue, the day's leads and calls, unanswered questions and readiness fixes used to be
 * five cards stacked on top of each other; they are one list now, with one primary button
 * (the top step's), and a step two sources both suggest is shown once.
 */
describe("next steps", () => {
  const OWNER: Me = { ...ME, permissions: ["calls:read", "leads:read", "org:manage"] };
  const nextSteps = async () =>
    await openNextSteps();
  const stepLinks = (card: HTMLElement) =>
    within(card)
      .getAllByRole("link")
      .filter((link) => link.closest("[data-step]") !== null)
      .map((link) => ({
        name: link.textContent,
        href: link.getAttribute("href"),
        primary: link.className.includes("bg-action"),
      }));

  it("ranks going live above the day's work, with only the top step's button filled", async () => {
    await renderClientPage(
      page,
      routes({
        "/v1/go-live": { ...NOT_OWED_GUIDE, owed_at: "2026-10-20T04:30:00Z", current: "verify" },
        "/v1/dashboard": { ...EMPTY_DASHBOARD, hot_leads_open: 2 },
      }),
    );
    const card = await nextSteps();
    await waitFor(() => expect(card.textContent).toContain("Go live: step 1 of 3"));
    // The button names the step it opens, so no line under the row repeats it.
    expect(stepLinks(card)).toEqual([
      { name: "Verify business", href: "/c/acme/go-live", primary: true },
      { name: "Follow up", href: "/c/acme/leads", primary: false },
    ]);
    // E-HOT: the `hot` stage is internal; no business reads "hot lead" (founder, 5 Nov 2026).
    expect(card.textContent).toContain("2 people reached a goal");
    expect(card.textContent?.toLowerCase()).not.toContain("hot");
  });

  const GAP = {
    id: "gap-1",
    agent_id: "agent-1",
    agent_name: "Reception",
    topic_key: "pricing",
    topic_label: "Pricing",
    status: "open",
    signal: "dont_know",
    occurrence_count: 3,
    call_count: 2,
    example_question: "How much is it?",
    example_answer: "I don't know.",
    first_seen_at: "2026-10-20T04:30:00Z",
    last_seen_at: "2026-10-22T04:30:00Z",
  };
  type Fix = { component: string; action: string; href: string; points: number };
  const readinessRead = (score: number, fixes: Fix[]) => ({
    score,
    agents: [{ agent_id: "agent-1", agent_name: "Reception", score, components: [], fixes }],
    top_fixes: fixes,
    computed_at: "2026-10-22T05:00:00Z",
  });

  it("shows a step two sources suggest once: unanswered questions and the readiness fix", async () => {
    await renderClientPage(
      page,
      routes({
        "/v1/knowledge-gaps?status=open&limit=20": { items: [GAP], open_count: 1, total: 1 },
        "/v1/readiness": readinessRead(62, [
          { component: "missed", action: "Teach it the answers callers asked for.", href: "/agents/agent-1?section=training", points: 20 },
          { component: "job", action: "Give it a job: an Inbound line or a campaign.", href: "/inbound", points: 20 },
        ]),
      }),
    );
    const card = await nextSteps();
    await waitFor(() => expect(card.textContent).toContain("1 question not answered"));
    await waitFor(() => expect(card.textContent).toContain("Give it a job: an Inbound line or a campaign."));
    expect(card.textContent).not.toContain("Teach it the answers callers asked for.");
    expect(stepLinks(card)).toEqual([
      { name: "Teach answer", href: "/c/acme/agents/agent-1?section=training&question=pricing", primary: false },
      { name: "Give it a job", href: "/c/acme/inbound", primary: false },
    ]);
  });

  it("explains the readiness figure: the share, its band in words, a meter and the fixes left", async () => {
    await renderClientPage(
      page,
      routes({
        "/v1/readiness": readinessRead(62, [
          { component: "job", action: "Give it a job: an Inbound line or a campaign.", href: "/inbound", points: 20 },
          { component: "live", action: "Put your saved changes live.", href: "/agents/agent-1", points: 12 },
        ]),
      }),
    );
    const card = await nextSteps();
    const meter = await within(card).findByRole("meter", { name: "Ready for calls" });
    expect(meter.getAttribute("aria-valuenow")).toBe("62");
    expect(meter.getAttribute("aria-valuetext")).toBe("62 out of 100, Nearly ready");
    expect(card.textContent).toContain("62%");
    expect(card.textContent).toContain("Nearly ready");
    expect(card.textContent).toContain("2 fixes to reach 100%");
    // Two fixes on one screen are two problems, each named by what it does, for its agent.
    expect(stepLinks(card).map((link) => link.name)).toEqual(["Give it a job", "Put changes live"]);
    expect(card.textContent).toContain("For Reception");
    expect(within(card).queryByRole("link", { name: "Fix" })).toBeNull();
  });

  it("says nothing is left to fix at 100", async () => {
    await renderClientPage(page, routes({ "/v1/readiness": readinessRead(100, []) }));
    const card = await nextSteps();
    expect(await within(card).findByText("Nothing left to fix")).toBeTruthy();
    expect(card.textContent).toContain("100%");
  });

  it("does not say an unanswered question twice: the question step stands for the setup reason", async () => {
    const answered = businessProfileFixture().setup;
    await renderClientPage(
      page,
      routes({
        "/v1/me": OWNER,
        "/v1/knowledge-gaps?status=open&limit=20": { items: [GAP], open_count: 1, total: 1 },
        "/v1/business-profile": businessProfileFixture({
          setup: {
            ...answered,
            steps: answered.steps.map((step) => (step.id === "faqs" ? { ...step, state: "todo" as const } : step)),
            complete: false,
            on_dashboard: true,
            nudges: [
              {
                step: "faqs",
                message: "1 caller asked questions in the last 14 days that your agent could not answer.",
                cause: "unanswered_questions",
              },
            ],
          },
        }),
      }),
    );
    const card = await nextSteps();
    await waitFor(() => expect(card.textContent).toContain("1 question not answered"));
    expect(card.textContent).not.toContain("could not answer");
    expect(within(card).queryByRole("link", { name: "Add common questions" })).toBeNull();
    expect(within(card).queryByRole("button", { name: "Hide from dashboard" })).toBeNull();
  });

  it("keeps a setup reason the question step does not cover, and leaves the gap reason off", async () => {
    const answered = businessProfileFixture().setup;
    await renderClientPage(
      page,
      routes({
        "/v1/me": OWNER,
        "/v1/knowledge-gaps?status=open&limit=20": { items: [GAP], open_count: 1, total: 1 },
        "/v1/business-profile": businessProfileFixture({
          setup: {
            ...answered,
            steps: answered.steps.map((step) =>
              step.id === "faqs" || step.id === "contacts" ? { ...step, state: "todo" as const } : step,
            ),
            complete: false,
            on_dashboard: true,
            nudges: [
              { step: "faqs", message: "1 caller asked questions your agent could not answer.", cause: "unanswered_questions" },
              { step: "contacts", message: "3 calls needed a person.", cause: "needed_a_person" },
            ],
          },
        }),
      }),
    );
    const card = await nextSteps();
    await waitFor(() => expect(card.textContent).toContain("1 question not answered"));
    expect(card.textContent).toContain("3 calls needed a person.");
    expect(card.textContent).not.toContain("could not answer");
  });

  it("lets the business setup stand for the readiness fix that asks for the same answers", async () => {
    const answered = businessProfileFixture().setup;
    await renderClientPage(
      page,
      routes({
        "/v1/me": OWNER,
        "/v1/readiness": readinessRead(70, [
          { component: "knowledge", action: "Add what you offer and what callers often ask.", href: "/knowledge", points: 20 },
        ]),
        "/v1/business-profile": businessProfileFixture({
          setup: {
            ...answered,
            steps: answered.steps.map((step) => (step.id === "faqs" ? { ...step, state: "todo" as const } : step)),
            complete: false,
            on_dashboard: true,
          },
        }),
      }),
    );
    const card = await nextSteps();
    expect(await within(card).findByRole("link", { name: "Add common questions" })).toBeTruthy();
    await waitFor(() => expect(card.textContent).toContain("70%"));
    expect(card.textContent).not.toContain("Add what you offer and what callers often ask.");
  });

  it("resumes the business's facts one question at a time, saying why when calls showed a gap", async () => {
    const answered = businessProfileFixture().setup;
    await renderClientPage(
      page,
      routes({
        "/v1/me": OWNER,
        "/v1/business-profile": businessProfileFixture({
          setup: {
            ...answered,
            steps: answered.steps.map((step) => (step.id === "contacts" ? { ...step, state: "todo" as const } : step)),
            complete: false,
            on_dashboard: true,
            nudges: [{ step: "contacts", message: "3 calls needed a person.", cause: "needed_a_person" }],
          },
        }),
      }),
    );
    const card = await nextSteps();
    expect(card.textContent).toContain("3 calls needed a person.");
    expect(card.textContent).toContain("1 of 8 steps left");
    expect(within(card).getByRole("link", { name: "Add who takes calls" }).getAttribute("href")).toBe(
      "/c/acme/settings/business?mode=steps&step=contacts",
    );
    expect(await within(card).findByRole("button", { name: "Hide from dashboard" })).toBeTruthy();
  });

  it("leaves the business's facts off when the server says they are not due", async () => {
    await renderClientPage(page, routes({ "/v1/me": OWNER }));
    const card = await nextSteps();
    expect(card.textContent).not.toContain("Finish your business details");
  });

  it("says it could not check readiness rather than all clear", async () => {
    await renderClientPage(page, routes({ "/v1/readiness": problem(503, { title: "Service unavailable" }) }));
    const card = await nextSteps();
    expect(await within(card).findByText("Couldn't check how ready your agents are")).toBeTruthy();
    expect(card.textContent).not.toContain("All clear. Nothing needs you.");
  });
});

describe("a poll that fails after the dashboard has arrived", () => {
  it("keeps the figures on screen under the notice rather than replacing the page", async () => {
    const table: Record<string, unknown> = routes();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    await renderClientPage(page, table, "acme", client);
    expect(await screen.findByRole("heading", { name: "This week" })).toBeTruthy();

    table["/v1/dashboard"] = problem(503, { title: "Service unavailable" });
    await act(async () => {
      await client.refetchQueries({ queryKey: ["dashboard"] });
    });

    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "This week" })).toBeTruthy();
  });
});

describe("a refresh of this week's figures or the cost per lead that fails", () => {
  it("keeps both figures on screen under their notices", async () => {
    const table: Record<string, unknown> = routes({
      "/v1/me": { ...ME, permissions: [...ME.permissions, "org:manage", "billing:read"] },
      "/v1/dashboard": { ...EMPTY_DASHBOARD, calls_7d: 8, calls_connected_7d: 8 },
      "/v1/analytics/stats?test_calls=false": stats({ calls: { value: "8", previous: "2", change_pct: "300.0" } }),
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    await renderClientPage(page, table, "acme", client);
    expect(await screen.findByText("₹30")).toBeTruthy();
    expect(await screen.findByText("Answer rate")).toBeTruthy();

    table["/v1/analytics/stats?test_calls=false"] = problem(503, { title: "Service unavailable" });
    table[COST_PER_RESULT_ROUTE] = problem(503, { title: "Service unavailable" });
    await act(async () => {
      await client.refetchQueries();
    });

    await waitFor(() => expect(screen.getAllByRole("alert").length).toBeGreaterThanOrEqual(2));
    expect(screen.getByText("₹30")).toBeTruthy();
    expect(screen.getByText("Answer rate")).toBeTruthy();
  });
});

describe("Pip's notes on the home screen (D-936, out of Pip's panel since 9 Nov 2026)", () => {
  it("shows Pip's own note with its button, and leaves out the queue's items it repeats", async () => {
    const own = {
      id: "0192f0aa-7777-7000-8000-000000000002",
      kind: "good_week",
      source: "pip" as const,
      tone: "success" as const,
      line: "Good week: 10 calls and 2 interested callers, both up on the week before.",
      button: { kind: "ask", label: "See the week", screen: null, route: null, prompt: "How did this week go?" },
      created_at: "2026-11-09T06:00:00Z",
      unread: false,
      dismissible: true,
    };
    const linked = {
      ...own,
      id: "linked:campaign_stalled",
      kind: "campaign_stalled",
      source: "linked" as const,
      line: "1 campaign has stopped calling.",
      dismissible: false,
    };
    await renderClientPage(page, routes({ "/v1/copilot/notes": { notes: [own, linked], unread: 0 } }));

    expect(await screen.findByText(own.line)).toBeTruthy();
    expect(screen.getByRole("button", { name: "See the week" })).toBeTruthy();
    expect(screen.queryByText(linked.line)).toBeNull();
  });
});

describe("a re-read that fails after the home screen's figures arrived", () => {
  it("keeps the latest calls, the spend and the credit on screen beside the notice", async () => {
    const call: CallSummary = {
      id: "c9",
      agent_id: "a1",
      campaign: null,
      inbound_line: null,
      agent_name: "Reception",
      direction: "inbound",
      status: "completed",
      caller_e164: "+919876543219",
      started_at: "2026-08-13T04:30:00Z",
      duration_s: 92,
      outcome_tag: "answered",
      summary_state: "ready",
      test_call: false,
      sentiment: "positive",
      summary: "Asked about the Sunday timings.",
      lead_id: null,
    };
    const table: Record<string, unknown> = routes({ "/v1/calls?limit=6": [call] });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    const { container } = await renderClientPage(page, table, "acme", client);
    expect(await screen.findByText("Asked about the Sunday timings.")).toBeTruthy();
    await screen.findByText("Calling credit left");
    await waitFor(() => expect(container.textContent).toContain("₹15,158"));
    expect(container.textContent).toContain("₹3,400");

    // The latest calls poll every few seconds; the money tiles re-read on focus.
    for (const path of ["/v1/calls?limit=6", "/v1/usage", "/v1/billing/wallet"]) {
      table[path] = problem(503, { title: "Service unavailable" });
    }
    await act(async () => {
      await client.refetchQueries({ queryKey: ["calls"] });
      await client.refetchQueries({ queryKey: ["usage"] });
      await client.refetchQueries({ queryKey: ["wallet"] });
    });
    await waitFor(() => expect(screen.getAllByRole("alert").length).toBeGreaterThanOrEqual(3));

    // They were true when read; a failed re-read says so beside them and hides nothing.
    expect(screen.getByText("Asked about the Sunday timings.")).toBeTruthy();
    expect(container.textContent).toContain("₹15,158");
    expect(container.textContent).toContain("₹3,400");
  });
});
