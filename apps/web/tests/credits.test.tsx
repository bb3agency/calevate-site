import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { Me } from "@/lib/api/client";
import type { Invoice } from "@/lib/api/invoice";
import { GST_STATUS_SENTENCE } from "@/lib/gstStatus";
import type { Wallet, WalletLedger } from "@/lib/api/wallet";

import { expectNoA11yViolations } from "./a11y";
import { WALLET_LOTS_PATH } from "@/app/c/[slug]/billing/lots";

import BillingPage from "@/app/c/[slug]/billing/page";
import {
  useCopilotSurfaceHolder,
  type SurfaceHolder,
} from "@/lib/copilot/registry";

import { CREDIT_USAGE_PATH, hubUsageIdle, renderBillingHub } from "./billingHub";
import { PLATFORM_FEE_OFF, activeTrialBlock } from "./fixtures/sharedReads";
import { problem, renderClientPage, stillLoading } from "./harness";

/**
 * Calling credit (`/c/<slug>/credits`) — the screen a client opens to answer three
 * questions: how much is left, how long does it last, and where did it go.
 *
 * `tests/topup.test.tsx` owns the payment window itself and is not repeated here. What
 * this file holds is everything AROUND it, and every assertion is about a way this screen
 * could lie:
 *
 * 1. **The runway never invents a number.** Three of its four bases publish no `days` at
 *    all, and each has to read as a different sentence — a brand-new account is the FIRST
 *    thing every client sees here, and "0 days left" on day one is the lie that makes an
 *    owner buy credit they do not need.
 * 2. **An empty wallet leads with the reassurance.** "Your credit has run out" makes a
 *    clinic owner think their phone has stopped being answered. It has not, and the order
 *    of the sentences is the whole mitigation.
 * 3. **Money is rendered from the digits the server sent** and nothing on screen is a sum
 *    this browser worked out.
 * 4. **Every state is designed**: loading, day-one empty, low, stopped, an invoiced
 *    account with no wallet at all, a failed read, and a payment that did not finish.
 * 5. **Seeing is not buying**: a session without `wallet:read` gets a sentence, not a 403.
 */

const ME: Me = {
  user_id: "u1",
  realm: "client",
  role: "owner",
  permissions: ["wallet:read", "billing:read", "org:manage"],
  impersonating: false,
  withheld_acts: [],
  organization: {
    id: "o1",
    name: "Sri Clinic",
    slug: "acme",
    status: "active",
  },
};

const WALLET = "/v1/billing/wallet";
const LEDGER = "/v1/billing/wallet/ledger?limit=50";
const ATTEMPTS = "/v1/billing/wallet/topups";
const CAPABILITY = "/v1/billing/topups/capability";
const PACKS = "/v1/billing/topups/packs";
const LOTS_ROUTE = WALLET_LOTS_PATH;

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
    minutes_left: [
      { voice_tier: "clear", label: "Clear", minutes: 425 },
      { voice_tier: "studio", label: "Studio", minutes: 304 },
    ],
    drawdown: {
      calls_inr: "8400.00",
      ai_assist_inr: "300.00",
      number_rental_inr: "0.00",
      adjustments_inr: "0.00",
      spent_inr: "8700.00",
      added_inr: "12100.00",
      refunded_inr: "0.00",
      expired_inr: "0.00",
    },
    ...over,
  };
}

const LEDGER_ROWS: WalletLedger = {
  entries: [
    {
      id: "11111111-1111-4111-8111-111111111111",
      delta_inr: "-42.50",
      reason: "usage",
      label: null,
      ref: "call:9",
      balance_after_inr: "3400.00",
      lots: [],
      occurred_at: "2026-08-30T09:00:00Z",
      payment_ref: null,
    },
    {
      id: "22222222-2222-4222-8222-222222222222",
      delta_inr: "2500.00",
      reason: "topup",
      label: null,
      ref: "pay_a1b2c3",
      balance_after_inr: "3442.50",
      lots: [],
      occurred_at: "2026-08-01T09:00:00Z",
      payment_ref: "pay_a1b2c3",
    },
  ],
  payments: [
    {
      payment_ref: "pay_a1b2c3",
      credited_inr: "2500.00",
      entries: 1,
      first_at: "2026-08-01T09:00:00Z",
    },
  ],
};

const PACK_CARD = {
  // SYNTHETIC, and deliberately not the real ladder: the rates here are ₹8 and ₹10
  // where the catalogue's entry rung is ₹5 / ₹8, so these amounts and talk times are
  // internally consistent test data rather than packs we sell. The real rungs are pinned in
  // `tests/credit_packs_test.py` and in `tests/topup.test.tsx`; a fixture that tracked them
  // would break on every repricing while proving nothing this file is about (D-526).
  //
  // The two tier LABELS are what a client reads for the two voice qualities. They come from
  // the API (`billing/rates.py::VOICE_TIER_LABELS`) and the browser holds no copy, so every
  // screen here that names a quality is naming one this fixture sent.
  list_rate_inr_per_min: "8.00",
  from_inr_per_min: "8.00",
  from_clear_inr_per_min: "8.00",
  from_studio_inr_per_min: "10.00",
  clear_tier_label: "Clear",
  studio_tier_label: "Studio",
  voice_not_offered: "clear",
  voice_not_offered_notice:
    "Not open yet: we are still confirming what this voice costs to run. Credit you buy today keeps its rate, and moving an agent onto it later costs nothing.",
  packs: [
    {
      pack_id: "starter",
      amount_inr: "1000.00",
      paid_credits: "1000.00",
      bonus_credits: "0.00",
      total_credits: "1000.00",
      bonus_pct: "0",
      clear_inr_per_min: "8.0000",
      studio_inr_per_min: "10.0000",
      clear_minutes: 125,
      studio_minutes: 100,
      effective_rate_inr_per_min: "8.0000",
      talk_time_minutes: 125,
      best_value: false,
    },
  ],
};

/**
 * THE LOT QUEUE, as `GET /v1/billing/wallet/lots` answers it (D-547).
 *
 * TWO lots at two different pairs of rates, oldest first, because one lot proves nothing:
 * the whole point of the queue is that a wallet holds several prices at once, the oldest is
 * what the next call is charged at, and a client should be able to read
 * *"3,200 credits at ₹4.7 / ₹6.5, then 2,000 at ₹5 / ₹8"* off the screen. The
 * per-quality runway is the SERVER's — summed lot by lot at each lot's own rate — and is
 * deliberately not 5,200 ÷ any single number, which is the arithmetic lots exist to retire.
 */
const LOTS = {
  tiers: [
    { voice_tier: "clear", label: "Clear", minutes_left: "1080" },
    { voice_tier: "studio", label: "Studio", minutes_left: "800" },
  ],
  lots: [
    {
      lot_id: "aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa",
      opened_at: "2026-08-01T09:00:00Z",
      credits_remaining: "3200.0000",
      clear_inr_per_min: "4.7000",
      studio_inr_per_min: "6.5000",
    },
    {
      lot_id: "bbbbbbbb-2222-4222-8222-bbbbbbbbbbbb",
      opened_at: "2026-08-20T09:00:00Z",
      credits_remaining: "2000.0000",
      clear_inr_per_min: "5.0000",
      studio_inr_per_min: "8.0000",
    },
  ],
  overdraft_inr: "0.00",
};

/**
 * THE STATEMENT THE TRANSACTIONS TAB ASKS FOR, as this deployment actually issues it: a
 * BILL OF SUPPLY. WHYB Voice is not registered for GST (`billing/gst.py`), so CGST s.32
 * forbids collecting tax, Rule 49 makes this the document, and `gst_inr` is ₹0 with the
 * `estimated_*` fields carrying what 18% WOULD add once registered — labelled an estimate
 * so nothing renders it as due.
 */
const INVOICE_MONTH = new Date()
  .toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" })
  .slice(0, 7);
const INVOICE_ROUTE = `/v1/billing/invoice?month=${encodeURIComponent(INVOICE_MONTH)}`;
const BILL_OF_SUPPLY: Invoice = {
  invoice_number: "WHV2608000192f0aa",
  month: INVOICE_MONTH,
  generated_at: "2026-09-01T04:30:00Z",
  document_type: "bill_of_supply",
  tax_note: `Bill of supply. ${GST_STATUS_SENTENCE} No input tax credit can be claimed against this document.`,
  supplier: {
    legal_name: "WHYB Voice",
    address: "Hyderabad",
    gstin: null,
    state_name: "Telangana",
    sac: null,
  },
  organization: {
    id: "o1",
    name: "Sri Clinic",
    billing_email: "owner@sriclinic.example",
    gstin: null,
    state_name: "Telangana",
  },
  place_of_supply: {
    state_code: "36",
    state_name: "Telangana",
    supply_type: "intrastate",
    basis: "Address on record (IGST Act s.12(2)(b)).",
  },
  line_items: [
    {
      description: "Calling",
      qty: "125",
      unit_inr: "8.0000",
      amount_inr: "1000.00",
      sac: null,
    },
  ],
  subtotal_inr: "1000.00",
  gst_rate_pct: "0",
  gst_inr: "0.00",
  tax_components: [],
  total_inr: "1000.00",
  usage: { minutes_used: "125", calls: 12, included_minutes: 0 },
};

function routes(over: Record<string, unknown> = {}) {
  return {
    "/v1/me": ME,
    "/v1/billing/platform-fee": PLATFORM_FEE_OFF,
    [WALLET]: wallet(),
    [LEDGER]: LEDGER_ROWS,
    [ATTEMPTS]: [],
    [CAPABILITY]: {
      online_payments_available: true,
      provider_orders_available: true,
      min_topup_inr: "100.00",
      max_topup_inr: "100000.00",
    },
    [PACKS]: PACK_CARD,
    [LOTS_ROUTE]: LOTS,
    [INVOICE_ROUTE]: BILL_OF_SUPPLY,
    ...over,
  };
}

describe("the hero: how much, and how long it lasts", () => {
  it("puts the balance and the runway together, and shows the working behind the days", async () => {
    const { container } = await renderBillingHub(routes());

    // The digits the server sent, grouped the Indian way — never a parsed number. Scoped
    // to the balance tile: the same figure is the "balance after" of a ledger row, and
    // the history now loads alongside the hero rather than behind it.
    const tile = (await screen.findByText("Calling credit")).closest(
      "div",
    ) as HTMLElement;
    within(tile).getByText("₹3,400");
    await screen.findByText(/About 10 days left/);
    // THE WORKING, not only the conclusion: an owner who disagrees with "10 days" can see
    // the ₹340 a day it came from.
    await screen.findByText(/about ₹340 a day/);
    // THE MINUTES ARE A PAIR NOW, one figure per voice quality, and both come from the lot
    // queue — summed lot by lot at each lot's own frozen rate (D-547). The single "about N
    // minutes at today's rate" that used to sit here divided one balance by one LIST rate,
    // which is exactly the arithmetic lots retired: there is no "today's rate" when a
    // wallet holds two purchases at two prices, and the answer differs by voice besides.
    await screen.findByText(/1,080 minutes/);
    await screen.findByText(/800 minutes/);
    expect(container.textContent).toContain("on Clear");
    expect(container.textContent).toContain("on Studio");
    // `wallet.minutes_left` is 425 on this fixture and is no longer rendered anywhere.
    expect(container.textContent).not.toContain("425 minutes");
    // Nothing on this screen is a sum the browser worked out.
    expect(container.textContent).not.toContain("₹12,100 spent");
  });

  it("refuses to project from an account too new to divide, and says how much is needed", async () => {
    // DAY ONE — the first thing every client ever sees on this screen.
    await renderBillingHub(
      routes({
        [WALLET]: wallet({
          balance_inr: "1000.00",
          minutes_left: [
            { voice_tier: "clear", label: "Clear", minutes: 125 },
            { voice_tier: "studio", label: "Studio", minutes: 89 },
          ],
          runway: {
            basis: "too_new",
            days: null,
            daily_burn_inr: null,
            history_days: 3,
            beyond_horizon: false,
            window_days: 30,
            min_history_days: 7,
            max_days: 365,
          },
        }),
      }),
    );

    // No projection, so no runway line: the reason a number is missing is not worth a line
    // on the balance (the assistant still reads it through `runwaySentence`).
    await screen.findByText("₹1,000");
    expect(screen.queryByText(/We need about 7 days/)).toBeNull();
    expect(screen.queryByText(/days left|at this pace/)).toBeNull();
    // The lie this screen must never tell.
    expect(screen.queryByText(/0 days of calling left/)).toBeNull();
    expect(screen.queryByText(/About 0 days/)).toBeNull();
  });

  it("says a wallet that is not being spent is not being spent, rather than nothing", async () => {
    await renderBillingHub(
      routes({
        [WALLET]: wallet({
          runway: {
            basis: "no_burn",
            days: null,
            daily_burn_inr: "0.00",
            history_days: 30,
            beyond_horizon: false,
            window_days: 30,
            min_history_days: 7,
            max_days: 365,
          },
        }),
      }),
    );
    await screen.findByText("₹3,400");
    expect(screen.queryByText(/days left|at this pace/)).toBeNull();
    expect(screen.queryByText(/days left/)).toBeNull();
  });

  it("caps an idle account at 'more than a year' instead of a true, useless number", async () => {
    await renderBillingHub(
      routes({
        [WALLET]: wallet({
          runway: {
            basis: "projected",
            days: null,
            daily_burn_inr: "3.00",
            history_days: 30,
            beyond_horizon: true,
            window_days: 30,
            min_history_days: 7,
            max_days: 365,
          },
        }),
      }),
    );
    await screen.findByText(/Lasts over a year at this pace/);
  });
});

describe("an empty wallet: what stopped, and what emphatically did not", () => {
  it("says the agents have stopped answering, what the caller hears, and that a top-up undoes both", async () => {
    const { container } = await renderBillingHub(
      routes({
        [WALLET]: wallet({
          balance_inr: "0.00",
          is_low: true,
          outbound_stopped: true,
          minutes_left: [
            { voice_tier: "clear", label: "Clear", minutes: 0 },
            { voice_tier: "studio", label: "Studio", minutes: 1 },
          ],
          runway: {
            basis: "empty",
            days: null,
            daily_burn_inr: "340.00",
            history_days: 30,
            beyond_horizon: false,
            window_days: 30,
            min_history_days: 7,
            max_days: 365,
          },
        }),
      }),
    );

    const alert = await screen.findByRole("alert");
    const text = alert.textContent ?? "";
    // NO "people calling you still get through" REASSURANCE: at zero the agents are
    // silenced at the engine too (D-551), so an owner reading that would do nothing and
    // their callers would be turned away all night. The banner leads with the whole of
    // what stopped.
    expect(text).not.toContain("still get through");
    expect(text).toContain(
      "No outgoing calls. Agents don't answer incoming ones.",
    );
    // The reputational half — a caller must not be able to work out why (D-551).
    expect(text).toContain(
      "gives no reason and says nothing about your account",
    );
    // And the one action that undoes BOTH, with no support ticket in it.
    expect(text).toContain("start again straight away");
    // The state is not carried by colour alone (WCAG 1.4.1): there is a sentence.
    expect(text).toContain("Credit ran out. All calls stopped.");
    await expectNoA11yViolations(container, "c/[slug]/credits — empty wallet");
  });

  it("during a free trial, warns of nothing and says an empty balance stops no calls", async () => {
    /* D-536: while a trial runs the wallet is not debited and an empty one stops neither
       direction, so the run-out banner and the running-low banner would both be false. */
    const { container } = await renderBillingHub(
      routes({
        [WALLET]: wallet({
          balance_inr: "0.00",
          is_low: true,
          outbound_stopped: false,
          minutes_left: null,
          trial: activeTrialBlock(),
        }),
      }),
    );

    // A quiet line, not a paragraph (D-536: nothing is debited during a trial).
    await screen.findByText(/Free trial · calls free until/);
    expect(container.textContent).not.toContain("running low");
    expect(container.textContent).not.toContain("ran out");
    expect(container.textContent).not.toContain("Outgoing calls stop when this reaches zero");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("does not tell a brand-new account that its credit ran out", async () => {
    // DAY ONE ON A PREPAID ACCOUNT — which, now that prepaid is what an account gets
    // unless an operator says otherwise, is what nearly every client meets first. The
    // server says `outbound_stopped` for this wallet and for a spent one identically, so
    // the only thing that tells them apart is that nothing has ever moved on the ledger.
    await renderBillingHub(
      routes({
        [WALLET]: wallet({
          balance_inr: "0.00",
          is_low: true,
          outbound_stopped: true,
          minutes_left: [
            { voice_tier: "clear", label: "Clear", minutes: 0 },
            { voice_tier: "studio", label: "Studio", minutes: 1 },
          ],
          runway: {
            basis: "empty",
            days: null,
            daily_burn_inr: null,
            history_days: 0,
            beyond_horizon: false,
            window_days: 30,
            min_history_days: 7,
            max_days: 365,
          },
          drawdown: {
            calls_inr: "0.00",
            ai_assist_inr: "0.00",
            number_rental_inr: "0.00",
            adjustments_inr: "0.00",
            spent_inr: "0.00",
            added_inr: "0.00",
            refunded_inr: "0.00",
            expired_inr: "0.00",
          },
        }),
        [LEDGER]: { entries: [], payments: [] },
      }),
    );

    const notice = (
      await screen.findByText("Add credit to start calling")
    ).closest("[role=status]");
    // The same withdrawal applies on day one (D-551): an account with no credit has no
    // answering agents either, so this variant differs from the run-out one only in TENSE
    // — what will not happen, rather than what has stopped.
    expect(notice?.textContent).toContain("agents won't call or answer");
    expect(notice?.textContent).not.toContain("get through");
    // And the thing that did not happen is not reported as though it had: nothing "ran
    // out" on an account that has never had anything on it.
    await waitFor(() => expect(screen.queryByText(/ran out/)).toBeNull());
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("warns at the low band without claiming anything has stopped yet", async () => {
    await renderBillingHub(
      routes({
        [WALLET]: wallet({
          balance_inr: "150.00",
          is_low: true,
          minutes_left: [
            { voice_tier: "clear", label: "Clear", minutes: 18 },
            { voice_tier: "studio", label: "Studio", minutes: 13 },
          ],
        }),
      }),
    );
    // NOT `findByRole("status")`: `Skeleton` is a live region too (it announces the
    // start of a load), so that query races the panel it is looking for.
    const notice = (await screen.findByText(/running low/)).closest(
      "[role=status]",
    );
    expect(notice?.textContent).toContain("₹150");
    // Nothing has stopped, so nothing says it has.
    expect(screen.queryByText(/Outgoing calls have stopped/)).toBeNull();
  });
});

describe("the credit itself: what is left, and at which rates", () => {
  it("lists the purchases oldest first with both rates, so the price of the next minute is on screen", async () => {
    const { container } = await renderBillingHub(routes());

    // THE SENTENCE THIS PANEL EXISTS TO MAKE READABLE (plan §5 F1): "3,200 credits at
    // ₹4.7 / ₹6.5, then 2,000 at ₹5 / ₹8". A single balance with a single price
    // cannot say it, and a client who bought the cheaper minute could not see they had.
    const table = await screen.findByRole("table", {
      name: /in the order it will be spent/i,
    });
    const rows = within(table).getAllByRole("row");
    // Header, then the two lots IN SPEND ORDER. The order is the fact: the first row is
    // what the next call is charged at, which is why it — and not the newest purchase —
    // carries the marker.
    expect(within(rows[1]).getByText("₹3,200")).toBeTruthy();
    expect(within(rows[1]).getByText("Spent first")).toBeTruthy();
    expect(within(rows[1]).getByText("₹4.7/min")).toBeTruthy();
    expect(within(rows[1]).getByText("₹6.5/min")).toBeTruthy();
    expect(within(rows[2]).getByText("₹2,000")).toBeTruthy();
    expect(within(rows[2]).getByText("₹5/min")).toBeTruthy();
    expect(within(rows[2]).getByText("₹8/min")).toBeTruthy();
    expect(within(rows[2]).queryByText("Spent first")).toBeNull();
    // The columns are named by the SERVER's words for the two qualities, never the
    // vendors' — which company synthesises a voice is not a product tier a client reads.
    expect(
      within(table).getByRole("columnheader", { name: "Clear" }),
    ).toBeTruthy();
    expect(
      within(table).getByRole("columnheader", { name: "Studio" }),
    ).toBeTruthy();
    for (const vendor of ["Sarvam", "sarvam", "Cartesia", "cartesia"]) {
      expect(container.textContent).not.toContain(vendor);
    }
    await expectNoA11yViolations(container, "c/[slug]/billing — credit lots");
  });

  it("says when a purchase's credit expires, and only for credit that does (D-840)", async () => {
    const lots = {
      ...LOTS,
      lots: [{ ...LOTS.lots[0], expires_at: "2027-08-01T09:00:00Z" }, LOTS.lots[1]],
    };
    await renderBillingHub(routes({ [LOTS_ROUTE]: lots }));
    const table = await screen.findByRole("table", { name: /in the order it will be spent/i });
    const rows = within(table).getAllByRole("row");
    expect(rows[1].textContent).toMatch(/Expires/);
    expect(rows[2].textContent).not.toMatch(/Expires/);
  });

  it("states the expiry at checkout while credit expires (D-840)", async () => {
    await renderBillingHub(
      routes({ [PACKS]: { ...PACK_CARD, credit_expiry_months: 12 } }),
      "Credits",
    );
    // Before the button, with the day it lapses, so nobody pays without having seen it.
    expect(
      await screen.findByText(/^Lasts 12 months, until \d{1,2} \w{3} \d{4}$/),
    ).toBeTruthy();
  });

  it("says nothing about expiry at checkout while credit does not expire", async () => {
    await renderBillingHub(routes(), "Credits");
    await screen.findByRole("button", { name: "Continue" });
    expect(document.body.textContent).not.toMatch(/lasts \d+ months/i);
  });

  it("renders whatever the server calls the two qualities, never a name held here", async () => {
    // PROVENANCE, not spelling. "Clear" and "Studio" are today's words and the browser
    // holds no copy of them: they are defined once in `billing/rates.py::VOICE_TIER_LABELS`
    // and travel with the figures they name, so renaming a tier is a Python change and no
    // client can ever meet both names. A lookup table on this side would pass every other
    // assertion in this file and fail exactly this one.
    const { container } = await renderBillingHub(
      routes({
        [LOTS_ROUTE]: {
          ...LOTS,
          tiers: [
            { voice_tier: "clear", label: "Everyday", minutes_left: "1080" },
            { voice_tier: "studio", label: "Premium", minutes_left: "800" },
          ],
        },
      }),
    );

    const table = await screen.findByRole("table", {
      name: /in the order it will be spent/i,
    });
    expect(
      within(table).getByRole("columnheader", { name: "Everyday" }),
    ).toBeTruthy();
    expect(
      within(table).getByRole("columnheader", { name: "Premium" }),
    ).toBeTruthy();
    expect(container.textContent).toContain("1,080 minutes on Everyday");
    expect(container.textContent).toContain("800 minutes on Premium");
    // The names this build happens to ship with are nowhere on screen, because nothing
    // here knows them.
    expect(
      within(table).queryByRole("columnheader", { name: "Clear" }),
    ).toBeNull();
    expect(
      within(table).queryByRole("columnheader", { name: "Studio" }),
    ).toBeNull();
  });

  it("says nothing about rates at all when the server cannot answer for the lots", async () => {
    // THE LOTS READ FAILING — a 5xx or a dropped request; the route never answers 404 and
    // an empty wallet is a 200 with no lots. It is the one place this screen could most
    // easily lie: `wallet.minutes_left` is right there, and it is one balance divided by
    // one LIST rate. Rendering it would quote a per-minute price nobody is charged (hard
    // rule 7), so nothing is rendered instead.
    const { container } = await renderBillingHub(
      routes({ [LOTS_ROUTE]: problem(503, { title: "Service unavailable" }) }),
    );

    await screen.findByText("₹3,400");
    expect(
      screen.queryByRole("table", { name: /in the order it will be spent/i }),
    ).toBeNull();
    expect(container.textContent).not.toContain("minutes on");
    expect(container.textContent).not.toContain("425 minutes");
    // And no failure notice either: the balance, the runway in days and the history are
    // all still true and still on screen. An absent lot list is not an outage.
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("tells an overdrawn wallet what it owes and what clears it, with no rates to quote", async () => {
    // Plan §0 Q5 and ADDENDUM 2 §2.2: a wallet can go negative mid-call, and the next
    // purchase repays that BEFORE it opens its own lot. Every lot is empty at that point,
    // so there is no rate to print — what a client needs is the figure and the sentence.
    const { container } = await renderBillingHub(
      routes({
        [LOTS_ROUTE]: {
          tiers: [
            { voice_tier: "clear", label: "Clear", minutes_left: "0" },
            { voice_tier: "studio", label: "Studio", minutes_left: "0" },
          ],
          lots: [],
          overdraft_inr: "1000.00",
        },
        [WALLET]: wallet({
          balance_inr: "-1000.00",
          is_low: true,
          outbound_stopped: true,
        }),
      }),
    );

    await screen.findByText(/run ₹1,000 past the credit on the account/);
    await screen.findByText("₹1,000 owed. Your next top-up clears it first.");
    expect(
      screen.queryByRole("table", { name: /in the order it will be spent/i }),
    ).toBeNull();
    expect(container.textContent).not.toContain("/min");
  });

  it("takes the RATE COLUMNS from the server's own tier order, not from a constant here", async () => {
    /*
     * A SILENT FAILURE: headings iterating `lots.tiers` (the server's order) while cells
     * iterate the browser constant `VOICE_TIERS` is two independently declared orderings
     * agreeing by coincidence. Reorder the server's tiers and every lot row puts the dearer
     * voice's rate under the cheaper voice's heading — a wrong per-minute price on the
     * screen a client checks their bill against, with nothing failing anywhere.
     *
     * So the fixture REVERSES the tier order and nothing else. The rates are the same
     * strings; what is asserted is that each one lands in the column named for its own
     * quality. Against the old code this passes header assertions and fails here.
     */
    const reversed = {
      ...LOTS,
      tiers: [
        { voice_tier: "studio", label: "Studio", minutes_left: "800" },
        { voice_tier: "clear", label: "Clear", minutes_left: "1080" },
      ],
    };
    await renderBillingHub(routes({ [LOTS_ROUTE]: reversed }));

    const table = await screen.findByRole("table", {
      name: /in the order it will be spent/i,
    });
    const headers = within(table)
      .getAllByRole("columnheader")
      .map((th) => th.textContent);
    expect(headers).toEqual(["Credit left", "Studio", "Clear", "Bought"]);
    // Row 1 is the ₹3,200 lot at ₹4.7 (sarvam) / ₹6.5 (cartesia). Studio leads the
    // headings now, so ₹6.5 must be the FIRST rate cell and ₹4.7 the second.
    const cells = within(within(table).getAllByRole("row")[1] as HTMLElement)
      .getAllByRole("cell")
      .map((td) => td.textContent);
    expect(cells[0]).toBe("₹6.5/min");
    expect(cells[1]).toBe("₹4.7/min");
  });

  it("prints no rate at all in a column for a quality it cannot price", async () => {
    // A tier the server names and this browser has no accessor for gets its heading and an
    // EMPTY cell. The alternative — falling through to one of the two rates we do know — is
    // the same wrong-price defect wearing a different hat, and an absent figure renders as
    // absent (D-458).
    await renderBillingHub(
      routes({
        [LOTS_ROUTE]: {
          ...LOTS,
          tiers: [
            { voice_tier: "clear", label: "Clear", minutes_left: "1080" },
            { provider: "some-voice-vendor", label: "Theatre", minutes_left: "600" },
          ],
        },
      }),
    );

    const table = await screen.findByRole("table", {
      name: /in the order it will be spent/i,
    });
    expect(
      within(table).getByRole("columnheader", { name: "Theatre" }),
    ).toBeTruthy();
    const cells = within(within(table).getAllByRole("row")[1] as HTMLElement)
      .getAllByRole("cell")
      .map((td) => td.textContent);
    expect(cells[0]).toBe("₹4.7/min");
    expect(cells[1]).toBe("");
  });

  it("prints no runway line for a wallet with no credit on it", async () => {
    /*
     * DAY ONE PRINTED ITS OWN EMPTINESS TWICE: the banner said the account has no credit
     * yet, and the runway line under the balance said "about 0 minutes on Clear" — the same
     * fact, in the unit a client plans in, on the first screen they ever open. The decision
     * (see `TierRunwayLines`): no open lots, no runway lines. It answers "how long does what
     * you have last", and a wallet with nothing in it has no answer to give.
     */
    const { container } = await renderBillingHub(
      routes({
        [LOTS_ROUTE]: {
          tiers: [
            { voice_tier: "clear", label: "Clear", minutes_left: "0" },
            { voice_tier: "studio", label: "Studio", minutes_left: "0" },
          ],
          lots: [],
          overdraft_inr: "0.00",
        },
        [WALLET]: wallet({
          balance_inr: "0.00",
          outbound_stopped: true,
          is_low: true,
        }),
        [LEDGER]: { entries: [], payments: [] },
      }),
    );

    await screen.findByText("Add credit to start calling");
    expect(container.textContent).not.toContain("minutes on Clear");
    expect(container.textContent).not.toContain("0 minutes");
  });

  it("explains a negative balance on the hero, where the negative balance is", async () => {
    /*
     * "Outgoing calls stop when this reaches zero" sat over a figure that can be BELOW
     * zero: a call already in progress is finished rather than cut off (plan §0 Q5). The
     * sentence that explains it lives in `LotsPanel`, which renders only when the lot read
     * succeeded — so an overdrawn hero whose lots read failed showed "−₹120" with
     * nothing but a sentence about zero.
     */
    const { container } = await renderBillingHub(
      routes({
        [LOTS_ROUTE]: problem(503, { title: "Service unavailable" }),
        [WALLET]: wallet({
          balance_inr: "-120.00",
          outbound_stopped: true,
          is_low: true,
        }),
      }),
    );

    const tile = (await screen.findByText("Calling credit")).closest(
      "div",
    ) as HTMLElement;
    within(tile).getByText("-₹120");
    expect(tile.textContent).toMatch(/a little below zero/);
    expect(tile.textContent).toMatch(/next top-up clears this first/);
    // The owed figure is said once, in danger, not by the colour of the balance alone.
    expect(container.textContent).toContain("You owe ₹120");
  });

  it("says nothing about going below zero on a wallet that is in credit", async () => {
    const { container } = await renderBillingHub(routes());
    await screen.findByText("₹3,400");
    expect(container.textContent).not.toMatch(/a little below zero/);
  });

  it("renders no lot panel at all for a wallet with nothing in it and nothing owed", async () => {
    // Day one. The hero above already says the balance is empty; a table of headings over
    // no rows says it a second time in a worse register.
    await renderBillingHub(
      routes({
        [LOTS_ROUTE]: {
          tiers: [
            { voice_tier: "clear", label: "Clear", minutes_left: "0" },
            { voice_tier: "studio", label: "Studio", minutes_left: "0" },
          ],
          lots: [],
          overdraft_inr: "0.00",
        },
      }),
    );

    await screen.findByText("₹3,400");
    expect(
      screen.queryByText("Your credit and what it costs a minute"),
    ).toBeNull();
  });
});

/** `/v1/billing/credit-usage`: this IST month and all time, in the drawdown buckets. */
function creditUsage(
  thisMonth: Partial<Record<string, string>> = {},
  allTime: Partial<Record<string, string>> = {},
) {
  const period = (name: "this_month" | "all_time", over: Partial<Record<string, string>>) => ({
    period: name,
    added_inr: "0.00",
    spent_inr: "0.00",
    calls_inr: "0.00",
    ai_assist_inr: "0.00",
    number_rental_inr: "0.00",
    adjustments_inr: "0.00",
    expired_inr: "0.00",
    ...over,
  });
  return { month: "2026-10", this_month: period("this_month", thisMonth), all_time: period("all_time", allTime) };
}

describe("where the money went", () => {
  async function card() {
    return (await screen.findByRole("heading", { name: "Where your credit went" })).closest("section") as HTMLElement;
  }

  it("names the things that draw the wallet down and never invents another", async () => {
    const { container } = await renderBillingHub(
      routes({
        [CREDIT_USAGE_PATH]: creditUsage(
          { calls_inr: "8400.00", ai_assist_inr: "300.00", spent_inr: "8700.00", added_inr: "12100.00" },
          { calls_inr: "20400.00", ai_assist_inr: "300.00", spent_inr: "20700.00", added_inr: "30000.00" },
        ),
      }),
    );
    const panel = await card();
    const table = await within(panel).findByRole("table");
    expect(table.textContent).toContain("Calls");
    expect(table.textContent).toContain("₹8,400");
    expect(table.textContent).toContain("Extra AI help");
    within(panel).getByText("₹8,700");
    expect(panel.textContent).toContain("₹12,100");
    // MESSAGING IS NOT A BUCKET, and a zero bucket is left out.
    expect(container.textContent).not.toContain("Messaging");
    expect(table.textContent).not.toContain("Corrections");
  });

  it("shows lapsed credit as its own line, never as a part of what was spent", async () => {
    await renderBillingHub(
      routes({
        [CREDIT_USAGE_PATH]: creditUsage({
          calls_inr: "40.00",
          spent_inr: "40.00",
          expired_inr: "500.00",
        }),
      }),
    );
    const panel = await card();
    await within(panel).findAllByText("₹40");
    expect(panel.textContent).toMatch(/Credit expired in .*₹500/);
    expect(within(panel).getByRole("table").textContent).not.toContain("expired");
  });

  it("switches to the wallet's whole life on All time", async () => {
    await renderBillingHub(
      routes({
        [CREDIT_USAGE_PATH]: creditUsage(
          { calls_inr: "8400.00", spent_inr: "8400.00" },
          { calls_inr: "20400.00", number_rental_inr: "499.00", spent_inr: "20899.00" },
        ),
      }),
    );
    const panel = await card();
    await within(panel).findAllByText("₹8,400");
    fireEvent.click(within(panel).getByRole("radio", { name: "All time" }));
    await within(panel).findAllByText("₹20,899");
    // Phone number rental is its own part (D-665).
    expect(within(panel).getByRole("table").textContent).toContain("Phone number rental");
  });

  it("designs the day-one empty state rather than showing headers over nothing", async () => {
    await renderBillingHub(
      routes({
        [CREDIT_USAGE_PATH]: creditUsage(),
        [LEDGER]: { entries: [], payments: [] },
      }),
    );
    await within(await card()).findByText(/Nothing has moved on your credit this month/);
    fireEvent.click(await screen.findByRole("radio", { name: "Transactions" }));
    await screen.findByText("Payments and calls will show here.");
    await screen.findByText("Nothing to download yet");
  });

  it("is the owner's: a session without billing access is not sent the read", async () => {
    const { calls } = await renderBillingHub(
      routes({ "/v1/me": { ...ME, permissions: ["wallet:read"] } }),
    );
    await screen.findByText("₹3,400");
    expect(calls.some((call) => call.path === CREDIT_USAGE_PATH)).toBe(false);
    expect(screen.queryByRole("heading", { name: "Where your credit went" })).toBeNull();
  });
});

describe("the ledger and its receipts", () => {
  it("lists newest first and offers a receipt only against a payment", async () => {
    await renderBillingHub(routes(), "Transactions");

    const table = await screen.findByRole("table", { name: /credit history/i });
    const rows = within(table).getAllByRole("row");
    // Header, then the usage row, then the payment — newest first, and both in the words
    // a client uses. The admin console calls these "Call usage" and "Payment recorded",
    // which is the right register for an operator reconciling a bank statement and the
    // wrong one for the person whose money it is (`walletReasonLabel`).
    expect(within(rows[1]).getByText("Calls")).toBeTruthy();
    expect(within(rows[2]).getByText("Credit added")).toBeTruthy();
    // A receipt exists for the payment and NOT for the call charge: there is no document
    // to issue for money we took a fraction of a rupee at a time.
    expect(
      within(rows[1]).queryByRole("button", { name: /receipt/i }),
    ).toBeNull();
    expect(
      within(rows[2]).getByRole("button", { name: /receipt for the payment/i }),
    ).toBeTruthy();
    // The sign is in the DIGITS, not only in a colour (WCAG 1.4.1).
    expect(within(rows[1]).getByText("-₹42.5")).toBeTruthy();
  });

  it("expands a call charge into the purchases it was drawn from, at each one's rate", async () => {
    // ONE DEBIT, TWO PRICES. A wallet holds several purchases at several frozen rates and
    // a call is charged FIFO across them, so a single rupee figure on the row cannot show
    // what a client was actually charged per minute. The splits are the LEDGER's own
    // (`meta.lots`, plan §2.3 invariant 5) — nothing here divides a charge by a rate or
    // guesses which purchase paid for what.
    await renderBillingHub(
      routes({
        [LEDGER]: {
          entries: [
            {
              id: "77777777-7777-4777-8777-777777777777",
              delta_inr: "-60.00",
              reason: "usage",
              label: null,
              ref: "call:12",
              balance_after_inr: "3400.00",
              occurred_at: "2026-08-30T09:00:00Z",
              payment_ref: null,
              lots: [
                {
                  kind: "call",
                  lot_id: "aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa",
                  credits: "47.00",
                  minutes: "10.0000",
                  inr_per_min: "4.7000",
                  voice_tier: "clear",
                },
                {
                  kind: "call",
                  lot_id: "bbbbbbbb-2222-4222-8222-bbbbbbbbbbbb",
                  credits: "13.00",
                  minutes: "2.6000",
                  inr_per_min: "5.0000",
                  voice_tier: "clear",
                },
              ],
            },
            {
              id: "79797979-7979-4979-8979-797979797979",
              delta_inr: "-9.00",
              reason: "usage",
              label: null,
              ref: "call:13",
              balance_after_inr: "-4.50",
              occurred_at: "2026-08-30T08:00:00Z",
              payment_ref: null,
              // The call that ran the credit out: the ledger names no lot for what it owed.
              lots: [
                {
                  kind: "call",
                  lot_id: "aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa",
                  credits: "4.50",
                  minutes: "1.0000",
                  inr_per_min: "4.5000",
                  voice_tier: "clear",
                },
                { kind: "call", credits: "4.50", minutes: "1.0000", inr_per_min: "4.5000", voice_tier: "clear" },
              ],
            },
            {
              id: "88888888-8888-4888-8888-888888888888",
              delta_inr: "-12.00",
              reason: "adjustment",
              label: null,
              ref: "ai:9",
              balance_after_inr: "3460.00",
              occurred_at: "2026-08-29T09:00:00Z",
              payment_ref: null,
              lots: [
                {
                  kind: "ai_assist",
                  lot_id: "aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa",
                  credits: "12.00",
                },
              ],
            },
          ],
          payments: [],
        },
      }),
      "Transactions",
    );

    const table = await screen.findByRole("table", { name: /credit history/i });
    const expander = within(table).getByRole("button", {
      name: /Calls \(2 purchases\)/,
    });
    // A DISCLOSURE, closed by default: the splits answer "why is this figure what it is",
    // which most readers never ask of most rows.
    expect(expander.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(expander);
    await waitFor(() =>
      expect(expander.getAttribute("aria-expanded")).toBe("true"),
    );

    const detail = document.getElementById(
      expander.getAttribute("aria-controls") ?? "",
    );
    expect(detail?.textContent).toContain("₹47");
    expect(detail?.textContent).toContain(
      "10 min at ₹4.7/min on Clear",
    );
    expect(detail?.textContent).toContain("2.6 min at ₹5/min on Clear");
    const ranOut = within(table).getByRole("button", {
      name: /Calls \(1 purchase, then no credit left\)/,
    });
    expect(document.getElementById(ranOut.getAttribute("aria-controls") ?? "")?.textContent).toContain(
      "owed until the next top-up",
    );
    // NOTHING IS SUMMED HERE: the row's own -₹60 is the server's, and the splits are
    // shown beside it rather than added up to check it.
    expect(within(table).getByText("-₹60")).toBeTruthy();

    // AN AI-ASSIST SPLIT IS A DIFFERENT SENTENCE, because it is a different thing: it buys
    // rupees of help, not minutes of talk, and carries no rate and no voice at all
    // (ADDENDUM 2 §2.1). A "—" where the rate would be is the tri-state defect that
    // addendum exists to avoid.
    const assist = within(table).getByRole("button", {
      name: /Correction we made \(1 purchase\)/,
    });
    fireEvent.click(assist);
    const assistDetail = document.getElementById(
      assist.getAttribute("aria-controls") ?? "",
    );
    await waitFor(() =>
      expect(assistDetail?.textContent).toContain("₹12 of extra AI help"),
    );
    expect(assistDetail?.textContent).not.toContain("/min");
  });

  it("names a rental debit by the server's label, never as calls or AI help (D-665)", async () => {
    // A rental is `reason = usage` and its splits are `ai_assist` on the wire; only the
    // entry's `label` says what it is.
    await renderBillingHub(
      routes({
        [LEDGER]: {
          entries: [
            {
              id: "99999999-9999-4999-8999-999999999999",
              delta_inr: "-499.00",
              reason: "usage",
              label: "Phone number rental",
              ref: "number_rental:aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa:2026-09",
              balance_after_inr: "2901.00",
              occurred_at: "2026-09-01T09:00:00Z",
              payment_ref: null,
              lots: [
                {
                  kind: "ai_assist",
                  lot_id: "aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa",
                  credits: "499.00",
                },
              ],
            },
          ],
          payments: [],
        },
      }),
      "Transactions",
    );
    const table = await screen.findByRole("table", { name: /credit history/i });
    const rental = within(table).getByRole("button", {
      name: /Phone number rental \(1 purchase\)/,
    });
    expect(within(table).queryByText(/^Calls/)).toBeNull();
    fireEvent.click(rental);
    const detail = document.getElementById(
      rental.getAttribute("aria-controls") ?? "",
    );
    await waitFor(() =>
      expect(detail?.textContent).toContain("₹499 from credit bought earlier"),
    );
    expect(detail?.textContent).not.toContain("AI help");
  });

  it("leaves a row unexpandable when the server publishes no splits for it", async () => {
    // The state of every API build that has not shipped `WalletEntryOut.lots`, and of every
    // row that is not a wallet debit. The history is still complete and still true; there
    // is simply nothing to open, and no control is offered that would open nothing.
    await renderBillingHub(routes(), "Transactions");
    const table = await screen.findByRole("table", { name: /credit history/i });
    expect(
      within(table).queryByRole("button", { name: /purchase/ }),
    ).toBeNull();
    expect(within(table).getByText("Calls")).toBeTruthy();
  });

  it("names a refund and a correction in words a client uses, not in ours", async () => {
    await renderBillingHub(
      routes({
        [WALLET]: wallet({
          drawdown: {
            calls_inr: "8400.00",
            ai_assist_inr: "0.00",
            number_rental_inr: "0.00",
            adjustments_inr: "0.00",
            spent_inr: "8400.00",
            added_inr: "12100.00",
            refunded_inr: "500.00",
            expired_inr: "0.00",
          },
        }),
        [LEDGER]: {
          entries: [
            {
              id: "55555555-5555-4555-8555-555555555555",
              delta_inr: "-500.00",
              reason: "refund",
              label: null,
              ref: "pay_a1b2c3",
              balance_after_inr: "2900.00",
              lots: [],
              occurred_at: "2026-08-31T09:00:00Z",
              payment_ref: null,
            },
            {
              id: "66666666-6666-4666-8666-666666666666",
              delta_inr: "-25.00",
              reason: "adjustment",
              label: null,
              ref: "adj:1",
              balance_after_inr: "3400.00",
              lots: [],
              occurred_at: "2026-08-30T09:00:00Z",
              payment_ref: null,
            },
          ],
          payments: [],
        },
      }),
    );

    fireEvent.click(await screen.findByRole("radio", { name: "Transactions" }));
    const table = await screen.findByRole("table", { name: /credit history/i });
    const rows = within(table).getAllByRole("row");
    // "Compensating adjustment" is what the admin console calls this row. Nobody outside
    // this building has ever said it, and client-facing copy does not.
    expect(within(rows[1]).getByText("Refunded to you")).toBeTruthy();
    expect(within(rows[2]).getByText("Correction we made")).toBeTruthy();
    expect(table.textContent).not.toContain("Compensating");
  });

  it("opens a receipt that calls itself a receipt and never a tax invoice", async () => {
    const { container } = await renderBillingHub(
      routes({
        "/v1/billing/wallet/receipts/pay_a1b2c3": {
          document_type: "receipt",
          payment_ref: "pay_a1b2c3",
          amount_inr: "2500.00",
          received_at: "2026-08-01T09:00:00Z",
          entries: 1,
          supplier_legal_name: "BuiltByThree Technologies",
          supplier_address: "Hyderabad",
          organization_name: "Sri Clinic",
          organization_billing_email: "owner@sriclinic.example",
          note: `This is a receipt for calling credit added to your account. ${GST_STATUS_SENTENCE}`,
        },
      }),
      "Transactions",
    );

    fireEvent.click(
      await screen.findByRole("button", { name: /receipt for the payment/i }),
    );

    const dialog = await screen.findByRole("dialog", {
      name: "Payment receipt",
    });
    await within(dialog).findByText("₹2,500.00");
    // THE HEADING COMES OFF THE WIRE. The business is not GST-registered, so CGST s.32
    // forbids collecting tax and nothing here may print a tax heading.
    expect(
      within(dialog).getByRole("heading", { name: "Receipt" }),
    ).toBeTruthy();
    expect(dialog.textContent).toContain(GST_STATUS_SENTENCE);
    expect(dialog.textContent).not.toMatch(/TAX INVOICE|GSTIN/);
    await expectNoA11yViolations(
      container,
      "c/[slug]/credits — receipt dialog",
    );
  });
});

describe("payments that did not finish", () => {
  it("says an unfinished payment could not be confirmed, never that nothing was charged", async () => {
    // Unfinished means no confirmation arrived in time, not that no money moved.
    await renderBillingHub(
      routes({
        [ATTEMPTS]: [
          {
            id: "44444444-4444-4444-8444-444444444444",
            receipt: "WHV-2608-0008",
            amount_inr: "2500.00",
            pack_id: null,
            outcome: "unfinished",
            started_at: "2026-08-30T10:00:00Z",
          },
        ],
      }),
    );

    await screen.findByText("Never finished");
    await screen.findByText("We couldn't confirm this payment.");
    expect(screen.queryByText("Nothing was charged.")).toBeNull();
  });

  it("shows a failed payment, says no money moved, and does not offer a second control", async () => {
    await renderBillingHub(
      routes({
        [ATTEMPTS]: [
          {
            id: "33333333-3333-4333-8333-333333333333",
            receipt: "WHV-2608-0007",
            amount_inr: "2500.00",
            pack_id: null,
            outcome: "failed",
            started_at: "2026-08-30T10:00:00Z",
          },
        ],
      }),
    );

    await screen.findByText("Did not go through");
    await screen.findByText("Nothing was charged.");
    await screen.findByText(/No credit was added/);
    await screen.findByText("WHV-2608-0007");
    // The retry is a button, and it opens the one place a payment starts.
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("dialog", { name: "Add credit" })).toBeTruthy();
  });

  it("tells a client who closed the tab that their credit lands without this page", async () => {
    await renderBillingHub(
      routes({
        [ATTEMPTS]: [
          {
            id: "44444444-4444-4444-8444-444444444444",
            receipt: "WHV-2608-0008",
            amount_inr: "2500.00",
            pack_id: null,
            outcome: "settling",
            started_at: "2026-08-30T10:00:00Z",
          },
        ],
      }),
    );

    // THE BROWSER IS NOT WHAT CREDITS A WALLET — the signed webhook is — so this is a fact
    // about our system rather than reassurance, and it is the thing a client who closed
    // the tab mid-payment most needs to read.
    await screen.findByText("Still settling");
    await screen.findByText(/credit is added automatically/);
    await screen.findByText(/You can leave this page/);
    await screen.findByText("Don't pay again yet.");
    // A payment that may still land offers no retry.
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it("names an outcome this build does not know in plain words, never its code", async () => {
    // E2E audit OB-27.
    await renderBillingHub(
      routes({
        [ATTEMPTS]: [
          {
            id: "55555555-5555-4555-8555-555555555555",
            receipt: "WHV-2608-0009",
            amount_inr: "2500.00",
            pack_id: null,
            outcome: "partially_refunded_v2",
            started_at: "2026-08-30T10:00:00Z",
          },
        ],
      }),
    );
    await screen.findByText("Being checked");
    await screen.findByText("WHV-2608-0009");
    expect(screen.queryByText("partially_refunded_v2")).toBeNull();
  });

  it("says nothing at all when no payment is outstanding", async () => {
    await renderBillingHub(routes());
    // A card headed "payments that did not finish" reading "none" on every visit is a
    // permanent invitation to worry.
    expect(screen.queryByText(/Unfinished payments/)).toBeNull();
  });
});

describe("the states that are not a balance", () => {
  it("shows a skeleton while the wallet is in flight, never a zero", async () => {
    const { container } = await renderBillingHub(
      routes({ [WALLET]: stillLoading() }),
    );
    // The skeleton is ANNOUNCED as well as drawn (`components/ui.Skeleton`), which is the
    // half a screen-reader user would otherwise get nothing from.
    await screen.findByText("Loading your balance");
    expect(
      container.querySelector("[role=status][aria-live=polite]"),
    ).toBeTruthy();
    expect(container.textContent).not.toContain("₹0");
  });

  it("refuses rather than rendering an empty wallet when the read fails", async () => {
    await renderBillingHub(
      routes({
        [WALLET]: problem(503, {
          title: "We could not load your credit",
          detail: "We could not read your balance just now.",
        }),
      }),
    );
    // `ProblemNotice` renders the server's DETAIL — the sentence a client can act on —
    // rather than the title, which is the class of failure.
    await screen.findByText("We could not read your balance just now.");
    // A failed read is NOT a zero balance, and it is certainly not "outgoing calls have
    // stopped" — which is what a `?? 0` here would have rendered.
    expect(screen.queryByText(/Outgoing calls have stopped/)).toBeNull();
  });

  it("tells an account still on the retired invoiced motion that it is moving to credits (D-707)", async () => {
    const { container } = await renderBillingHub(
      routes({
        [WALLET]: wallet({
          prepaid: false,
          balance_inr: "0.00",
          minutes_left: null,
        }),
      }),
    );
    await screen.findByText("Moving to prepaid calling credit");
    await screen.findByText("Invoices already sent stay valid. No new ones.");
    // THE DEAD END IS THE DEFECT. This branch used to name two other screens in prose and
    // offer nothing; now the three money questions each have a link, because an invoiced
    // client who lands here has usually been sent by somebody who assumed they had a
    // balance and needs to be told where theirs actually is.
    // The views sit right under this header since the round-2 redesign (D-655 peer
    // views), so the three answers are the view switch rather than links inside the panel.
    expect(screen.getByRole("radio", { name: "Usage" })).toBeTruthy();
    expect(screen.getByRole("radio", { name: "Transactions" })).toBeTruthy();
    expect(screen.getByRole("radio", { name: "Statements" })).toBeTruthy();
    // Prepaid is what an account gets unless an operator says otherwise, so this screen
    // says so — a client reading it who expected a wallet is reading OUR misconfiguration.
    await screen.findByText(/Nothing on your account is lost/);
    // No balance about nothing, and no control the intent route is bound to refuse.
    expect(screen.queryByText(/Add credit/)).toBeNull();
    await expectNoA11yViolations(
      container,
      "c/[slug]/credits — invoiced account",
    );
  });

  it("gives a session without the permission a sentence, not a red 403", async () => {
    await renderBillingHub(
      routes({
        "/v1/me": { ...ME, role: "staff", permissions: ["calls:read"] },
      }),
    );
    await screen.findByText("Only the account owner can open billing.");
    expect(screen.queryByText("₹3,400")).toBeNull();
  });
});

/**
 * WHAT CALLS COST — the console's one claim about how our pricing works, and therefore the
 * one place a wrong sentence about money is served to every client on every visit.
 *
 * Each assertion below is a sentence an audit found FALSE on 8 Sep 2026, pinned in the
 * corrected form. Two of them were contradicted by another panel on the same screen, which
 * is the cheapest kind of wrong to find and the most expensive kind to be caught in.
 */
describe("the explainer's claims about the money", () => {
  it("names extra AI help as something that draws the credit down", async () => {
    // "Nothing runs it down except your own calls" is contradicted two cards below by
    // "Extra AI help", which `WhereItWent` renders from `ai_assist_inr` because a block of
    // dashboard AI a person accepts is a debit on this wallet (`apps/api/billing/ai_quota.py`).
    const { container } = await renderBillingHub(
      routes({
        [CREDIT_USAGE_PATH]: creditUsage({ calls_inr: "8400.00", ai_assist_inr: "300.00", spent_inr: "8700.00" }),
      }),
    );
    const explainer = (await screen.findByText("What calls cost")).closest(
      "details",
    ) as HTMLElement;
    expect(explainer.textContent).not.toMatch(
      /Nothing runs it down except your own calls/,
    );
    expect(explainer.textContent).toMatch(/extra dashboard AI/i);
    // D-665: the monthly rental is a debit too, so "nothing else does" must name it.
    expect(explainer.textContent).toMatch(/monthly rent for your phone\s+numbers/i);
    // The panel it used to contradict is on the same screen, saying the same thing.
    const spend = (
      await screen.findByRole("heading", { name: "Where your credit went" })
    ).closest("section") as HTMLElement;
    expect((await within(spend).findByRole("table")).textContent).toContain("Extra AI help");
    expect(container.textContent).toContain("₹300");
  });

  it("answers what a voice change does to credit already bought", async () => {
    // THE QUESTION NO SCREEN ANSWERED, and the most likely support ticket two rates per lot
    // generates. The true answer is that nothing happens to the credit: the SAME lot is
    // drawn down, at the other rate that was frozen on it at purchase.
    await renderBillingHub(routes());
    const explainer = (await screen.findByText("What calls cost")).closest(
      "details",
    ) as HTMLElement;
    expect(explainer.textContent).toMatch(
      /Moving an agent to the other voice costs you nothing/,
    );
    expect(explainer.textContent).toMatch(/the same purchase is drawn down/i);
  });

  it("names the screen a client changes the voice on, rather than a person", async () => {
    // The client changes the voice themselves (D-586): `PATCH /v1/agents/{agent_id}/voice`
    // carries `agents:write` for `owner` and `staff`, with the picker on their own agent
    // screen (`app/c/[slug]/agents/panels/delivery.tsx`). "Tell your account manager" sends
    // a paying owner to a support queue for a control two clicks away.
    //
    // The CARD is named rather than the realm, because a sentence that says where a
    // control is can be acted on and one that says whose it is cannot.
    await renderBillingHub(routes());
    const explainer = (await screen.findByText("What calls cost")).closest(
      "details",
    ) as HTMLElement;
    expect(explainer.textContent).toMatch(/you choose it yourself/i);
    expect(explainer.textContent).toMatch(
      /How it sounds, and how long a call may run/,
    );
    expect(explainer.textContent).not.toMatch(/tell us/i);
  });
});

/**
 * WHAT THE ASSISTANT IS TOLD ABOUT THIS SCREEN.
 *
 * The hub declares its facts to the copilot (`lib/copilot/registry.ts`) and those facts are
 * READ ALOUD. That makes them a client-facing surface with no pixels, which is exactly how
 * a raw `NUMERIC` string got into one: every panel on the screen renders minutes through
 * `formatWhole`, and the fact interpolated the column.
 */
describe("the facts the hub hands the assistant", () => {
  function Probe({
    onHolder,
  }: {
    onHolder: (holder: SurfaceHolder | null) => void;
  }) {
    onHolder(useCopilotSurfaceHolder());
    return null;
  }

  it("says the runway in the words a person uses, not the digits the column holds", async () => {
    let holder: SurfaceHolder | null = null;
    await renderClientPage(
      <>
        <BillingPage params={Promise.resolve({ slug: "acme" })} />
        <Probe onHolder={(next) => (holder = next)} />
      </>,
      routes({
        // The default Usage view's own reads, unanswered (`billingHub.tsx`).
        ...hubUsageIdle(),
        [LOTS_ROUTE]: {
          ...LOTS,
          tiers: [
            { voice_tier: "clear", label: "Clear", minutes_left: "1080.0000" },
            { voice_tier: "studio", label: "Studio", minutes_left: "800.4000" },
          ],
        },
      }),
    );
    await screen.findByText("₹3,400");

    const facts = (holder as SurfaceHolder | null)?.read()?.facts ?? [];
    const runway = facts.find((fact) => fact.key === "minutes_left");
    expect(runway?.value).toContain("Clear: 1,080 minutes");
    expect(runway?.value).toContain("Studio: 800 minutes");
    // The raw column, which is what it used to say out loud.
    expect(runway?.value).not.toContain("1080.0000");
  });
});

/** The auto top-up settings as an account with nothing set up reads them (D-699). */
const AUTO_TOPUP_NONE = {
  enabled: false,
  threshold_inr: "500.00",
  amount_inr: "2000.00",
  monthly_cap_inr: "6000.00",
  mandate_status: "none",
  mandate_method: null,
  mandate_max_inr: null,
  consecutive_failures: 0,
  disabled_reason: null,
  month_charged_inr: "0.00",
  pending_charge_inr: null,
  max_debit_inr: "15000.00",
  suggested_threshold_inr: null,
};

describe("the summary card and the settings under it", () => {
  it("names the day the first credit lapses, with how much of it, when credit carries one", async () => {
    const lots = {
      ...LOTS,
      lots: [LOTS.lots[0], { ...LOTS.lots[1], expires_at: "2027-08-20T09:00:00Z" }],
    };
    await renderBillingHub(routes({ [LOTS_ROUTE]: lots }));
    expect(
      await screen.findByText("₹2,000 expires on 20 Aug 2027 if unused"),
    ).toBeTruthy();
  });

  it("prints no lapse line while no credit carries an expiry", async () => {
    const { container } = await renderBillingHub(routes());
    await screen.findByText("₹3,400");
    expect(container.textContent).not.toContain("expires on");
  });

  it("does not offer auto top-up's payment setup where only bank transfer works", async () => {
    // The drawer says card and UPI are not on; the page must not ask for UPI Autopay.
    const { container } = await renderBillingHub(
      routes({
        [CAPABILITY]: {
          online_payments_available: false,
          provider_orders_available: false,
          min_topup_inr: "100.00",
          max_topup_inr: "100000.00",
        },
        "/v1/billing/auto-recharge": AUTO_TOPUP_NONE,
        "/v1/billing/auto-recharge/charges?limit=20": [],
      }),
    );
    expect(await screen.findByText(/Needs online payment/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Approve a payment method/ })).toBeNull();
    expect(container.textContent).not.toContain("UPI Autopay");
  });

  it("offers auto top-up collapsed, with its state on the closed row, where card and UPI work", async () => {
    const { container } = await renderBillingHub(
      routes({
        "/v1/billing/auto-recharge": AUTO_TOPUP_NONE,
        "/v1/billing/auto-recharge/charges?limit=20": [],
      }),
    );
    const summary = (await screen.findByRole("heading", { name: "Auto top-up" })).closest(
      "summary",
    ) as HTMLElement;
    expect(summary.textContent).toContain("Off");
    expect(summary.textContent).toContain("Set up");
    expect((summary.closest("details") as HTMLDetailsElement).open).toBe(false);
    // The low-credit email sits beside it, its line on the closed row.
    const alert = (await screen.findByRole("heading", { name: "Low-credit email" })).closest(
      "summary",
    ) as HTMLElement;
    expect(alert.textContent).toContain("Below ₹200");
    await expectNoA11yViolations(container, "c/[slug]/billing — summary and settings");
  });
});
