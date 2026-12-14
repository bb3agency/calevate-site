import { fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ADMIN_ME_PATH, type AdminMe } from "@/app/admin/access";
import TenantCreditsPage from "@/app/admin/tenants/[tenantId]/credits/page";
import type { TenantSummary } from "@/lib/api/admin";
import {
  LEDGER_LIMIT,
  adjustmentsPath,
  creditAdjustmentConfirmation,
  creditsPath,
  restatementsPath,
  topupRestatementConfirmation,
  type AdjustmentResult,
  type Credits,
  type LedgerEntry,
  type Payment,
  type RestatementResult,
  type TopUpResult,
} from "@/lib/api/credits";

import type { CreditLot, OverridePack } from "@/lib/api/creditLots";
import { paidPath } from "@/lib/api/paidStatus";
import { trialPath } from "@/lib/api/trials";

import { expectNoA11yViolations } from "./a11y";
import { renderAdminRoute, routeParams } from "./adminRoute";
import { problem, type Routes } from "./harness";

/**
 * Credits — the screen that replaced a hand-assembled curl on the money-in path.
 *
 * What these pin, worst first:
 *
 * 1. **A REPEATED reference must read as "already recorded", never as a fresh credit.**
 *    Both outcomes are 200 and differ only by `TopUpOut.recorded`, so a screen that
 *    ignored the flag would tell an operator they had just credited a client who was
 *    already paid — and the entry cannot be taken back, so the belief is what causes the
 *    damage (they go looking for the "extra" money, or refund it). This is the assertion
 *    the slice exists for.
 * 2. **A failed READ withholds the form.** §52 with money on it: "no entries on this
 *    wallet" is also a real state, and it is the one an operator resolves by crediting.
 *    Writing against a ledger nobody can see removes the only check that catches a
 *    payment a colleague recorded an hour ago.
 * 3. **Money leaves as the exact STRING that was typed.** `TopUpIn.amount_inr` accepts a
 *    JSON number and the route refuses one (hard rule 7); a `Number()` anywhere on this
 *    path turns ₹2500.10 into a paise dispute.
 * 4. **The confirmation is the reference, typed twice**, and the button is dead until the
 *    two match — the only guard that catches a transcription error BEFORE the write.
 * 5. **The compensating-entry path is on the screen**, because the ledger is append-only
 *    and the operator who needs that sentence is the one who has already clicked.
 */

const TENANT = "0192f0aa-5555-7000-8000-0000000000a1";
const TENANT_PATH = `/v1/admin/tenants/${TENANT}`;
const CREDITS_PATH = creditsPath(TENANT);
const CREDITS_READ = `${CREDITS_PATH}?limit=${LEDGER_LIMIT}`;
const ADJUST_PATH = adjustmentsPath(TENANT);
const RESTATE_PATH = restatementsPath(TENANT);
const REF = "UTR-902311";
const ENTRY = "0192f0aa-5555-7000-8000-0000000000b1";

function tenant(): TenantSummary {
  return {
    id: TENANT,
    name: "Sri Traders",
    slug: "sri-traders",
    status: "active",
    plan_tier: "prepaid",
    vertical_template: "clinic",
    live_agents: 1,
    calls_7d: 0,
    leads: 0,
    last_call_at: null,
    holds: [],
    capped: false,
  };
}

const ME: AdminMe = {
  realm: "admin",
  user_id: "0192f0aa-5555-7000-8000-0000000000a2",
  role: "operator",
  permissions: ["org:read", "billing:read", "admin:tenants"],
};

function entry(over: Partial<LedgerEntry> = {}): LedgerEntry {
  return {
    id: ENTRY,
    delta_inr: "2500.00",
    reason: "topup",
    ref: REF,
    balance_after_inr: "2500.00",
    occurred_at: "2026-08-12T05:30:00Z",
    // How much of this entry a compensating adjustment can still take back — the
    // server's figure, because the console does no decimal arithmetic on money.
    reversible_inr: "2500.00",
    ...over,
  };
}

function correction(over: Partial<AdjustmentResult> = {}): AdjustmentResult {
  return {
    tenant_id: TENANT,
    entry_id: "0192f0aa-5555-7000-8000-0000000000c1",
    corrects_entry_id: ENTRY,
    ref: `adjust:${ENTRY}:2500.00`,
    delta_inr: "-2500.00",
    balance_inr: "0.00",
    is_low: true,
    recorded: true,
    stops_dialling: false,
    // A correction that takes credit AWAY restates the corrected entry's own lot and opens
    // none, so `AdjustmentOut.lot` is null — required on the wire, and null is the answer.
    lot: null,
    // The portion of a downward correction that reached no lot and became overdraft. It is
    // a required FIGURE on this route rather than a nullable one, so "nothing overdrawn" is
    // "0.00" — the operator always sees how far past their credit the client was pushed,
    // and never has to tell an absent answer from a zero one. (`RestatementOut` carries the
    // same field as null, correctly: that route only ever restates upward.)
    lot_shortfall_inr: "0.00",
    ...over,
  };
}

/**
 * ONE BANK TRANSFER, as the server groups it — the anchor row plus any restatement of
 * it, summed. `entries: 1` is a payment that has never been restated, which is every
 * payment until somebody records one for too little.
 */
function payment(over: Partial<Payment> = {}): Payment {
  return {
    payment_ref: REF,
    credited_inr: "2500.00",
    refundable_inr: "2500.00",
    entries: 1,
    first_at: "2026-08-12T05:30:00Z",
    ...over,
  };
}

function restatement(over: Partial<RestatementResult> = {}): RestatementResult {
  return {
    tenant_id: TENANT,
    entry_id: "0192f0aa-5555-7000-8000-0000000000d1",
    payment_ref: REF,
    ref: `restated:${REF}:50000.00`,
    added_inr: "47500.00",
    credited_inr: "50000.00",
    balance_inr: "50000.00",
    is_low: false,
    recorded: true,
    lot: null,
    lot_shortfall_inr: null,
    ...over,
  };
}

function credits(over: Partial<Credits> = {}): Credits {
  return {
    tenant_id: TENANT,
    balance_inr: "2500.00",
    is_low: false,
    low_balance_threshold_inr: "200.00",
    granted_inr: "0.00",
    paid_inr: "2500.00",
    entries: [entry()],
    payments: [payment()],
    // REQUIRED on `CreditsOut` since D-547, so the default wallet is one with no OPEN lot —
    // a real state (nothing credited yet, or everything spent), not "the API said nothing".
    lots: [],
    override_packs: OVERRIDE_PACKS,
    ...over,
  };
}

function result(over: Partial<TopUpResult> = {}): TopUpResult {
  return {
    tenant_id: TENANT,
    entry_id: "0192f0aa-5555-7000-8000-0000000000b2",
    payment_ref: "UTR-900042",
    amount_inr: "2500.10",
    balance_inr: "5000.10",
    is_low: false,
    recorded: true,
    lot: null,
    ...over,
  };
}

function render(routes: Partial<Routes> = {}) {
  return renderAdminRoute(
    <TenantCreditsPage params={routeParams({ tenantId: TENANT })} />,
    {
      [TENANT_PATH]: tenant(),
      [ADMIN_ME_PATH]: ME,
      [CREDITS_READ]: credits(),
      // The trial control reads its own endpoint (D-577). `null` is the server's answer for
      // a client who has never been given a trial, which is what every case in this file is
      // about; answering it here rather than in each test keeps those tests' premise about
      // the WALLET. A test about the trial itself is `adminTrial.test.tsx`.
      [trialPath(TENANT)]: null,
      [paidPath(TENANT)]: {
        tenant_id: TENANT,
        paid: true,
        paid_at: "2026-09-12T05:30:00Z",
        via: "wallet_topup",
        reason: null,
        trial: "none",
      },
      ...routes,
    },
  );
}

/**
 * Every write on the credits screen opens in a drawer over the wallet, one at a time
 * (D-661): "Record a payment" from the header, the rest from "Fix or adjust".
 */
async function openAct(title: string) {
  if (title === "Record a payment") {
    fireEvent.click(await screen.findByRole("button", { name: "Record a payment" }));
    return;
  }
  fireEvent.click(await screen.findByRole("button", { name: "Fix or adjust" }));
  fireEvent.click(await screen.findByRole("button", { name: new RegExp(`^${title}`) }));
}

/**
 * The wallet history is one ledger with a type filter (redesign #2): "Payments" is a
 * filter chip showing one line per bank transfer; the lots are their own section and are
 * always on screen, so asking for them only waits for the heading.
 */
async function showView(name: "Payments" | "Lots") {
  if (name === "Lots") {
    await screen.findByText("Credit lots — what the balance is made of");
    return;
  }
  fireEvent.click(await screen.findByRole("button", { name: /^Payments$/ }));
}

/** Fill the form the way an operator does: reference, reference again, amount. */
async function fillTopUp(reference: string, amount: string) {
  await openAct("Record a payment");
  const ref = (await screen.findByLabelText(
    "Bank reference (UTR / RRN)",
  )) as HTMLInputElement;
  fireEvent.change(ref, { target: { value: reference } });
  fireEvent.change(screen.getByLabelText("Type the reference again"), {
    target: { value: reference },
  });
  fireEvent.change(screen.getByLabelText("Amount received (₹)"), {
    target: { value: amount },
  });
}

function submit() {
  fireEvent.click(screen.getByRole("button", { name: /^Credit / }));
}

/** Fill the correction the way an operator does: entry, amount, amount again, why. */
async function fillCorrection(
  entryId: string,
  amount: string,
  why = "wrong client",
) {
  await openAct("Correct a wrong entry");
  const select = (await screen.findByLabelText(
    "Entry to correct",
  )) as HTMLSelectElement;
  fireEvent.change(select, { target: { value: entryId } });
  fireEvent.change(screen.getByLabelText("Amount to take back (₹)"), {
    target: { value: amount },
  });
  fireEvent.change(screen.getByLabelText("Type the amount again"), {
    target: { value: amount },
  });
  fireEvent.change(screen.getByLabelText("Why (required)"), {
    target: { value: why },
  });
}

function correctButton(): HTMLButtonElement {
  return screen.getByRole("button", {
    name: /^(Take .* back off|Put .* back on|Correct this entry|Correcting)/,
  }) as HTMLButtonElement;
}

/** Fill the restatement the way an operator does: payment, total, total again, why. */
async function fillRestatement(
  paymentRef: string,
  total: string,
  why = "statement shows 50,000; the 2,500 was a transposition",
) {
  await openAct("A payment was for more than we recorded");
  const select = (await screen.findByLabelText(
    "Payment to restate",
  )) as HTMLSelectElement;
  fireEvent.change(select, { target: { value: paymentRef } });
  fireEvent.change(screen.getByLabelText("Total the bank moved (₹)"), {
    target: { value: total },
  });
  fireEvent.change(screen.getByLabelText("Type the total again"), {
    target: { value: total },
  });
  fireEvent.change(
    screen.getByLabelText("Why this was under-recorded (required)"),
    {
      target: { value: why },
    },
  );
}

function restateButton(): HTMLButtonElement {
  return screen.getByRole("button", {
    name: /^(Restate |Restating)/,
  }) as HTMLButtonElement;
}

describe("the credits screen", () => {
  it("records a payment and sends the amount as the exact string, never a number", async () => {
    const { calls } = await render({
      [`POST ${CREDITS_PATH}`]: result(),
    });

    await fillTopUp("UTR-900042", "2500.10");
    submit();

    await waitFor(() => {
      expect(
        calls.some(
          (call) => call.method === "POST" && call.path === CREDITS_PATH,
        ),
      ).toBe(true);
    });
    const post = calls.find(
      (call) => call.method === "POST" && call.path === CREDITS_PATH,
    );
    const body = JSON.parse(post?.body ?? "{}");
    // The whole of hard rule 7 at the last inch: a JSON number here is REFUSED by the
    // route rather than rounded, and 2500.10 through a binary float is the reason.
    expect(typeof body.amount_inr).toBe("string");
    expect(body.amount_inr).toBe("2500.10");
    expect(body.payment_ref).toBe("UTR-900042");
    // An unwritten note is `null`, not `""`: the entry's `meta` should not carry an
    // empty string somebody later reads as "a note was left".
    expect(body.note).toBeNull();
    // The admin session with the tenant in the PATH, never an impersonating one:
    // `admin:tenants` is in MUTATING_PERMISSIONS and D-22 refuses those to an acting-as
    // session.
    expect(post?.headers["X-Impersonate-Org"]).toBeUndefined();
    // A recorded payment is credit the client can spend, so it takes step-up (D-731),
    // bound to the tenant.
    expect(post?.headers["X-Confirm-Action"]).toBe(`record_payment:${TENANT}`);

    await screen.findByText("Recorded: ₹2,500.10 credited");
    expect(document.body.textContent).toContain("₹5,000.10");
  });

  it("keeps the receipt of a recorded payment when the wallet cannot be read again", async () => {
    let recorded = false;
    await render({
      [CREDITS_READ]: () => (recorded ? problem(503, { title: "Upstream unavailable" }) : credits()),
      [`POST ${CREDITS_PATH}`]: () => {
        recorded = true;
        return result();
      },
    });

    await fillTopUp("UTR-900042", "2500.10");
    submit();

    await screen.findByText("Upstream unavailable");
    expect(screen.getByText("Recorded: ₹2,500.10 credited")).toBeTruthy();
  });

  it("reads a repeated reference as ALREADY RECORDED, not as a second credit", async () => {
    // The same 200 the route answers on a replay: the existing entry, `recorded: false`,
    // and a balance that did not move. The only thing separating this from a fresh
    // credit is the flag.
    await render({
      [`POST ${CREDITS_PATH}`]: result({
        recorded: false,
        payment_ref: REF,
        amount_inr: "2500.00",
        balance_inr: "2500.00",
        entry_id: entry().id,
      }),
    });

    await fillTopUp(REF, "2500.00");
    submit();

    await screen.findByText("Already recorded. Nothing was credited");
    expect(document.body.textContent).toContain("no second entry was written");
    expect(document.body.textContent).toContain("has not been credited twice");
    // NOT a failure: no refusal panel anywhere on the screen.
    expect(screen.queryByRole("alert")).toBeNull();
    // And NOT a fresh credit. This is the belief that causes the damage — the money is
    // already unrecoverable by the time anyone acts on it.
    expect(document.body.textContent).not.toContain("Recorded: ₹");
  });

  it("warns before the click when the reference is already on the ledger", async () => {
    // A preview from the entries already on screen, one-directional by design: a match
    // is a fact worth saying; an absence proves nothing, because this list is the newest
    // 50 and the server checks the whole ledger.
    await render();

    await fillTopUp(REF, "2500.00");

    await waitFor(() => {
      expect(document.body.textContent).toContain(
        "That reference is already on this ledger",
      );
    });
    expect(document.body.textContent).toContain("Sending it again credits nothing");
    // Not blocked: submitting a repeat is harmless and is how the operator finds out.
    expect(
      (screen.getByRole("button", { name: /^Credit / }) as HTMLButtonElement)
        .disabled,
    ).toBe(false);
  });

  it("cautions about an internal space without normalizing it away", async () => {
    // The one double-credit path double keying cannot catch: an operator who reads a
    // space off the statement types it both times. The server keys on the exact string,
    // so silently stripping it here would make the console's key differ from the
    // ledger's — the caution is raised and the value is sent verbatim.
    const { calls } = await render({
      [`POST ${CREDITS_PATH}`]: result(),
    });

    await fillTopUp("UTR 900042", "2500.00");
    await waitFor(() => {
      expect(document.body.textContent).toContain(
        "This reference has a space inside it",
      );
    });

    submit();
    await waitFor(() => {
      expect(calls.some((call) => call.method === "POST")).toBe(true);
    });
    const post = calls.find((call) => call.method === "POST");
    expect(JSON.parse(post?.body ?? "{}").payment_ref).toBe("UTR 900042");
  });

  it("keeps the button dead until the reference has been typed twice and matches", async () => {
    await render();

    await openAct("Record a payment");
    const ref = (await screen.findByLabelText(
      "Bank reference (UTR / RRN)",
    )) as HTMLInputElement;
    fireEvent.change(ref, { target: { value: "UTR-900042" } });
    fireEvent.change(screen.getByLabelText("Amount received (₹)"), {
      target: { value: "2500.00" },
    });

    const button = () =>
      screen.getByRole("button", { name: /^Credit / }) as HTMLButtonElement;
    expect(button().disabled).toBe(true);
    expect(screen.getByText(/Type the reference a second time/)).toBeDefined();

    // A near miss — the transposition this control exists to catch.
    fireEvent.change(screen.getByLabelText("Type the reference again"), {
      target: { value: "UTR-900024" },
    });
    expect(button().disabled).toBe(true);
    expect(screen.getByText(/These two do not match/)).toBeDefined();

    fireEvent.change(screen.getByLabelText("Type the reference again"), {
      target: { value: "UTR-900042" },
    });
    expect(button().disabled).toBe(false);
  });

  it("refuses a malformed amount before the click, without parsing it", async () => {
    await render();

    await fillTopUp("UTR-900042", "₹2,500.10");

    expect(screen.getByText(/no commas, no ₹ sign/)).toBeDefined();
    expect(
      (screen.getByRole("button", { name: /^Credit / }) as HTMLButtonElement)
        .disabled,
    ).toBe(true);
  });

  it("withholds the form entirely when the ledger could not be read", async () => {
    await render({
      [CREDITS_READ]: problem(503, {
        title: "Upstream unavailable",
        detail: "We could not read this client's wallet.",
        retryable: true,
      }),
    });

    await screen.findByText(
      "We could not read this wallet, so nothing can be credited to it here",
    );
    expect(screen.queryByRole("button", { name: /^Credit / })).toBeNull();
    expect(screen.queryByLabelText("Bank reference (UTR / RRN)")).toBeNull();
    // The three sentences a failed read must never produce: a balance, an empty ledger,
    // or a wallet that reads healthy. Each is a REAL state with a different remedy.
    expect(document.body.textContent).not.toContain("₹0");
    expect(document.body.textContent).not.toContain("On the wallet now");
    expect(document.body.textContent).not.toContain(
      "Nothing has ever been written to this ledger",
    );
  });

  it("states an empty ledger as an empty ledger, but only after a successful read", async () => {
    await render({
      [CREDITS_READ]: credits({
        balance_inr: "0.00",
        is_low: true,
        entries: [],
      }),
    });

    await screen.findByText("Nothing has ever been written to this ledger");
    expect(document.body.textContent).toContain("₹0.00");
    // The server's own verdict, displayed and not recomputed from the balance.
    expect(document.body.textContent).toContain(
      "Below the low-balance line of ₹200.00",
    );
  });

  it("disables the write, with its reason, for a session that may not make it", async () => {
    await render({
      [ADMIN_ME_PATH]: { ...ME, permissions: ["org:read", "billing:read"] },
    });

    await openAct("Record a payment");
    const button = (await screen.findByRole("button", {
      name: /^Credit /,
    })) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    expect(
      (screen.getByLabelText("Bank reference (UTR / RRN)") as HTMLInputElement)
        .disabled,
    ).toBe(true);
    // A RestrictionNote beside the dead control, not a 403 after the click — and one
    // sentence PER control, so it is never ambiguous which button is being explained.
    expect(
      screen.getByText(/record a payment on this client's wallet/),
    ).toBeDefined();
    await openAct("Correct a wrong entry");
    expect(
      screen.getByText(/correct an entry on this client's wallet/),
    ).toBeDefined();
  });

  it("routes each mistake to the remedy that repairs it", async () => {
    await render();

    await screen.findByText("If a credit was wrong");
    await openAct("Record a payment");
    expect(document.body.textContent).toContain("There is no undo");
    // The duplicate case still belongs to the reconciliation tool: a duplicate is
    // DETECTED, and its correction is keyed on a fingerprint of the rows it cancels — not
    // something an operator can type into a form.
    expect(document.body.textContent).toContain(
      "cancelled by our reconciliation tool",
    );
    // …and the sentence this slice deleted. The console HAS a control for the wrong
    // client and the wrong amount now, so the card must not still send people away.
    expect(document.body.textContent).not.toContain("There is no control for this");
    expect(document.body.textContent).toContain("Correct a wrong entry");
  });

  it("scans clean once the form is filled and its notices are on screen", async () => {
    // The a11y sweep (tests/a11y.test.tsx) scans this screen at FIRST PAINT, where the
    // field errors, the duplicate-reference notice and the outcome panel do not exist.
    // They are markup with labels and colours of their own, so they are scanned here —
    // the device tests/dataRights.test.tsx uses for its certificate.
    await render({
      [`POST ${CREDITS_PATH}`]: result({ recorded: false }),
      [`POST ${ADJUST_PATH}`]: correction({
        balance_inr: "-500.00",
        stops_dialling: true,
      }),
      [`POST ${RESTATE_PATH}`]: restatement(),
    });

    await fillTopUp(REF, "2500.00");
    submit();
    await screen.findByText("Already recorded. Nothing was credited");
    // The correction panel's own notices too — the selected-entry box and the outcome,
    // including the one that only appears when a client has just been stopped dialling.
    await fillCorrection(ENTRY, "2500.00");
    fireEvent.click(correctButton());
    await screen.findByText(
      "Sri Traders cannot place or answer calls until this wallet is topped up",
    );
    // …and the restatement panel's, which has a chosen-payment notice and an outcome of
    // its own. Three forms, three sets of markup that first paint never sees.
    await fillRestatement(REF, "50000.00");
    fireEvent.click(restateButton());
    await screen.findByText("Restated: ₹47,500.00 credited to Sri Traders");

    await expectNoA11yViolations(
      // The filled form is the open drawer, a dialog portalled onto <body>.
      screen.getByRole("dialog"),
      "admin/tenants/[tenantId]/credits (filled)",
    );
    // AN EXPLICIT BUDGET, because this test drives three forms to completion and then runs
    // axe over the result — it is the longest single case in this suite and it sat just
    // under vitest's 5s default, so it timed out under a loaded full-suite run and passed
    // alone. A flake that only appears in CI is the worst kind to diagnose; 30s is far
    // above what it takes and still far below "a hang looks like a pass".
  }, 30_000);
});

/**
 * Correcting a wrong entry — the control that did not exist.
 *
 * `POST .../credits` refused a negative amount with "record a compensating adjustment
 * instead" and this screen said, truthfully, that there was no such thing. These pin the
 * five properties that make the replacement safe, worst first:
 *
 * 1. **A repeated correction must read as "already corrected", never as a second debit.**
 *    Both outcomes are 200 and differ only by `recorded`, and this direction is the
 *    expensive one: an operator who believes they have just taken ₹50,000 off a client
 *    twice goes looking for money that never moved.
 * 2. **The step-up header is sent for the dangerous DIRECTION and only that one**, which
 *    is the route's own rule. Sending it always would make the confirmation meaningless;
 *    sending it never would make every wrong-client correction a 403.
 * 3. **`stops_dialling` is rendered as itself.** A correction that silently stops a
 *    client's calling is the consequence an operator must not learn from the client.
 * 4. **The amount is double-keyed and the reason is required** — the two guards
 *    proportional to money leaving an account on our say-so.
 * 5. **A refusal is a refusal.** The server's problem+json is rendered and the draft
 *    survives it, so the operator can correct the amount rather than retype everything.
 */
describe("correcting a wrong entry", () => {
  it("appends a compensating entry, with the confirmation the direction demands", async () => {
    const { calls } = await render({
      [`POST ${ADJUST_PATH}`]: correction(),
    });

    await fillCorrection(
      ENTRY,
      "2500.00",
      "paid by Sri Traders, credited here by mistake",
    );
    fireEvent.click(correctButton());

    await waitFor(() => {
      expect(
        calls.some(
          (call) => call.method === "POST" && call.path === ADJUST_PATH,
        ),
      ).toBe(true);
    });
    const post = calls.find(
      (call) => call.method === "POST" && call.path === ADJUST_PATH,
    );
    const body = JSON.parse(post?.body ?? "{}");
    // A POSITIVE magnitude as a STRING. The sign is the route's to derive from the entry
    // — the one thing a form must never be trusted with (hard rule 7 for the string).
    expect(typeof body.amount_inr).toBe("string");
    expect(body.amount_inr).toBe("2500.00");
    expect(body.corrects_entry_id).toBe(ENTRY);
    expect(body.reason).toBe("paid by Sri Traders, credited here by mistake");
    // Taking credit AWAY is the dangerous direction, so the header goes on the wire —
    // bound to the ENTRY, so a confirmation captured here cannot be replayed elsewhere.
    expect(post?.headers["X-Confirm-Action"]).toBe(
      creditAdjustmentConfirmation(ENTRY),
    );
    // The admin session with the tenant in the path, never an impersonating one (D-22).
    expect(post?.headers["X-Impersonate-Org"]).toBeUndefined();

    await screen.findByText("Corrected: -₹2,500.00 taken back");
    expect(document.body.textContent).toContain(
      "The entry it cancels is still there too",
    );
  });

  it("sends NO confirmation when the correction puts credit back", async () => {
    // Reversing a call charge credits the client. That is not the dangerous direction,
    // and a header the route does not ask for is a confirmation of nothing.
    const charge = entry({
      id: "0192f0aa-5555-7000-8000-0000000000b9",
      delta_inr: "-80.00",
      reason: "usage",
      ref: "0192f0aa-0000-7000-8000-00000000000c",
      balance_after_inr: "2420.00",
      reversible_inr: "80.00",
    });
    const { calls } = await render({
      [CREDITS_READ]: credits({
        balance_inr: "2420.00",
        entries: [charge, entry()],
      }),
      [`POST ${ADJUST_PATH}`]: correction({
        corrects_entry_id: charge.id,
        delta_inr: "80.00",
        balance_inr: "2500.00",
        is_low: false,
      }),
    });

    await fillCorrection(charge.id, "80.00", "the call never connected");
    expect(document.body.textContent).toContain("puts credit back on this wallet");
    fireEvent.click(
      screen.getByRole("button", { name: /^Put ₹80.00 back on/ }),
    );

    await waitFor(() => {
      expect(
        calls.some(
          (call) => call.method === "POST" && call.path === ADJUST_PATH,
        ),
      ).toBe(true);
    });
    const post = calls.find(
      (call) => call.method === "POST" && call.path === ADJUST_PATH,
    );
    expect(post?.headers["X-Confirm-Action"]).toBeUndefined();
    await screen.findByText("Corrected: ₹80.00 credited back");
  });

  it("reads a repeated correction as ALREADY CORRECTED, not as a second debit", async () => {
    await render({
      [`POST ${ADJUST_PATH}`]: correction({ recorded: false }),
    });

    await fillCorrection(ENTRY, "2500.00");
    fireEvent.click(correctButton());

    await screen.findByText("Already corrected. Nothing moved");
    expect(document.body.textContent).toContain("no second one was written");
    expect(document.body.textContent).toContain("has not been debited twice");
    // NOT a failure, and NOT a fresh debit — the belief that causes the damage.
    expect(screen.queryByRole("alert")).toBeNull();
    expect(document.body.textContent).not.toContain("Corrected: -₹");
  });

  it("says out loud when the correction has stopped the client dialling", async () => {
    await render({
      [`POST ${ADJUST_PATH}`]: correction({
        balance_inr: "-12000.00",
        stops_dialling: true,
      }),
    });

    await fillCorrection(ENTRY, "2500.00");
    fireEvent.click(correctButton());

    await screen.findByText(
      "Sri Traders cannot place or answer calls until this wallet is topped up",
    );
    // ⚠ THIS USED TO ASSERT "Inbound calls are unaffected". D-551 made that false: at or
    // below zero the agents are silenced at the engine too, and an operator who believes
    // the old sentence declines to chase a payment that is holding a phone line down.
    expect(document.body.textContent).toContain("refuses every outbound call");
    expect(document.body.textContent).toContain("answering incoming ones");
    expect(document.body.textContent).not.toContain("Inbound calls are unaffected");
  });

  it("keeps the button dead until the entry, both amounts and the reason are in", async () => {
    await render();

    // The consequences are stated before anything is chosen — above the control, not
    // revealed by filling it in.
    await openAct("Correct a wrong entry");
    const upfront = await screen.findByText(/There is no undo, here either/);
    expect(upfront).toBeDefined();

    expect(correctButton().disabled).toBe(true);
    expect(screen.getByText(/Pick the entry that was wrong/)).toBeDefined();

    fireEvent.change(screen.getByLabelText("Entry to correct"), {
      target: { value: ENTRY },
    });
    expect(correctButton().disabled).toBe(true);
    expect(
      screen.getByText(/Enter how much of that entry to take back/),
    ).toBeDefined();

    fireEvent.change(screen.getByLabelText("Amount to take back (₹)"), {
      target: { value: "2500.00" },
    });
    expect(correctButton().disabled).toBe(true);
    expect(screen.getByText(/Type the amount a second time/)).toBeDefined();

    // A near miss — the transposition double keying exists to catch.
    fireEvent.change(screen.getByLabelText("Type the amount again"), {
      target: { value: "2500.10" },
    });
    expect(correctButton().disabled).toBe(true);
    expect(screen.getByText(/These two do not match/)).toBeDefined();

    fireEvent.change(screen.getByLabelText("Type the amount again"), {
      target: { value: "2500.00" },
    });
    expect(correctButton().disabled).toBe(true);
    expect(
      screen.getByText(/Say why\. It is stored on the entry/),
    ).toBeDefined();

    fireEvent.change(screen.getByLabelText("Why (required)"), {
      target: { value: "wrong client" },
    });
    expect(correctButton().disabled).toBe(false);
  });

  it("refuses a signed or malformed amount before the click, without parsing it", async () => {
    await render();

    await fillCorrection(ENTRY, "-2500.00");
    expect(
      screen.getByText(
        /Never a minus sign — the direction comes from the entry/,
      ),
    ).toBeDefined();
    expect(correctButton().disabled).toBe(true);
  });

  it("offers only entries that still have something to take back", async () => {
    const spent = entry({
      id: "0192f0aa-5555-7000-8000-0000000000b7",
      ref: "UTR-ALREADY-FIXED",
      reversible_inr: "0.00",
    });
    await render({
      [CREDITS_READ]: credits({ entries: [spent, entry()] }),
    });

    await openAct("Correct a wrong entry");
    const select = (await screen.findByLabelText(
      "Entry to correct",
    )) as HTMLSelectElement;
    const values = Array.from(select.options).map((option) => option.value);
    // A fully corrected entry is a dead option, and offering one is the defect §52
    // named — the route would refuse it, after the click.
    expect(values).not.toContain(spent.id);
    expect(values).toContain(ENTRY);
    // …and the ledger says WHY it is missing, rather than leaving it unexplained.
    expect(document.body.textContent).toContain("fully corrected");
  });

  it("says so plainly when there is nothing left to correct", async () => {
    await render({
      [CREDITS_READ]: credits({
        balance_inr: "0.00",
        is_low: true,
        entries: [entry({ reversible_inr: "0.00" })],
      }),
    });

    await openAct("Correct a wrong entry");
    await screen.findByText(
      /Every entry on this wallet has already been taken back in full/,
    );
    expect(screen.queryByLabelText("Entry to correct")).toBeNull();
    expect(document.body.textContent).not.toContain("Correct this entry");
  });

  it("renders the server's refusal and keeps the draft", async () => {
    // The ceiling is the SERVER's: this console shows `reversible_inr` but never
    // enforces it, so the refusal has to be legible and the values have to survive it.
    await render({
      [`POST ${ADJUST_PATH}`]: problem(422, {
        type: "https://calevate.tech/problems/adjustment_exceeds_entry",
        title: "Request rejected by a business rule",
        detail:
          "That entry has ₹400.00 left to take back, and this asks for ₹600.01.",
        kind: "business_rule",
        remediation: "Correct at most what is left of the entry.",
      }),
    });

    await fillCorrection(ENTRY, "600.01");
    fireEvent.click(correctButton());

    await screen.findByText(/That entry has ₹400.00 left to take back/);
    expect(document.body.textContent).toContain(
      "Correct at most what is left of the entry",
    );
    // The draft survives, so the operator edits the amount instead of retyping the lot.
    expect(
      (screen.getByLabelText("Why (required)") as HTMLInputElement).value,
    ).toBe("wrong client");
    expect(
      (screen.getByLabelText("Amount to take back (₹)") as HTMLInputElement)
        .value,
    ).toBe("600.01");
  });

  it("disables the correction, with its reason, for a session that may not make it", async () => {
    await render({
      [ADMIN_ME_PATH]: { ...ME, permissions: ["org:read", "billing:read"] },
    });

    await openAct("Correct a wrong entry");
    await screen.findByLabelText("Entry to correct");
    expect(correctButton().disabled).toBe(true);
    expect(
      (screen.getByLabelText("Entry to correct") as HTMLSelectElement).disabled,
    ).toBe(true);
    expect(
      (screen.getByLabelText("Why (required)") as HTMLInputElement).disabled,
    ).toBe(true);
  });

  it("withholds the correction with the form when the ledger could not be read", async () => {
    // A correction names a specific ledger row, so a ledger nobody can read is a row
    // nobody can name — the same §52 argument as the top-up form, one step stronger.
    await render({
      [CREDITS_READ]: problem(503, {
        title: "Upstream unavailable",
        retryable: true,
      }),
    });

    await screen.findByText(
      "We could not read this wallet, so nothing can be credited to it here",
    );
    expect(screen.queryByLabelText("Entry to correct")).toBeNull();
  });
});

/**
 * Restating an under-recorded payment (D-89) — the control whose absence had a
 * workaround worse than the gap.
 *
 * `POST .../credits` refuses a second amount under one reference, correctly: that
 * refusal is what stops one bank transfer being credited twice. The documented remedy
 * was a second top-up under an invented reference (`UTR-123-part2`), which puts a string
 * on the ledger the bank never printed and quietly ends reconciliation. These pin the
 * six properties that make the replacement safe, worst first:
 *
 * 1. **The operator sends the TOTAL the bank moved, never the difference.** The
 *    difference is a well-formed number no validator can tell from a correct one, so the
 *    guards are the word "total" on every control and the figure the payment credits
 *    TODAY on screen beside the field. If a future edit lets a difference reach the wire
 *    as a total, this is the test that has to fail.
 * 2. **The confirmation goes on the wire for EVERY restatement and carries the AMOUNT.**
 *    Unlike the adjustment, which gates one direction and binds to an entry id. Sending
 *    it never would make every repair a 403; sending it without the amount would let a
 *    confirmation for ₹50,000 travel with a request for ₹500,000.
 * 3. **A repeat must read as "already restated", never as a second credit.** Both
 *    outcomes are 200 and differ only by `recorded`.
 * 4. **The payment reads as ONE bank transfer afterwards.** `credited_inr` is the figure
 *    compared against a statement, and the payments table is where that comparison
 *    happens — the ledger below shows rows, this shows transfers.
 * 5. **The total is double-keyed and the reason is required**, the same two guards the
 *    correction panel uses, on the field that decides how much money appears.
 * 6. **A refusal is a refusal.** The server's problem+json renders and the draft
 *    survives it, so the operator fixes the number rather than retyping everything.
 */
describe("the restatement confirmation", () => {
  it("is sent at two decimals, which is what the server compares it to", () => {
    // The server builds `restate_topup:<ref>:<to_paise(amount)>`; a figure typed without
    // paise used to be echoed as typed and refused every time.
    expect(topupRestatementConfirmation("UTR1", "50000")).toBe("restate_topup:UTR1:50000.00");
    expect(topupRestatementConfirmation("UTR1", " 50000.5 ")).toBe(
      "restate_topup:UTR1:50000.50",
    );
  });
});

describe("restating an under-recorded payment", () => {
  it("sends the TOTAL as a string, with the confirmation that carries the amount", async () => {
    const { calls } = await render({
      [`POST ${RESTATE_PATH}`]: restatement(),
    });

    await fillRestatement(REF, "50000.00");
    fireEvent.click(restateButton());

    await waitFor(() => {
      expect(
        calls.some(
          (call) => call.method === "POST" && call.path === RESTATE_PATH,
        ),
      ).toBe(true);
    });
    const post = calls.find(
      (call) => call.method === "POST" && call.path === RESTATE_PATH,
    );
    const body = JSON.parse(post?.body ?? "{}");
    // The TOTAL the bank moved, as a STRING (hard rule 7 — the route refuses a JSON
    // number). Emphatically NOT "47500.00", which is the difference and is what an
    // operator reaches for when a control is worded even slightly loosely.
    expect(typeof body.corrected_amount_inr).toBe("string");
    expect(body.corrected_amount_inr).toBe("50000.00");
    expect(body.payment_ref).toBe(REF);
    expect(body.reason).toBe(
      "statement shows 50,000; the 2,500 was a transposition",
    );
    // Every call, and bound to the exact figure — a confirmation captured for one total
    // must not be able to travel with a request for another.
    expect(post?.headers["X-Confirm-Action"]).toBe(
      topupRestatementConfirmation(REF, "50000.00"),
    );
    // The admin session with the tenant in the path, never an impersonating one (D-22).
    expect(post?.headers["X-Impersonate-Org"]).toBeUndefined();

    await screen.findByText("Restated: ₹47,500.00 credited to Sri Traders");
    // The assertion the whole slice exists for, in the sentence an operator reads.
    expect(document.body.textContent).toContain("now credits ₹50,000.00");
    expect(document.body.textContent).toContain("one bank transfer");
  });

  it("shows what the payment credits TODAY, so the total is not mistaken for the difference", async () => {
    await render();

    await openAct("A payment was for more than we recorded");
    const select = (await screen.findByLabelText(
      "Payment to restate",
    )) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: REF } });

    // The figure this restatement will be measured against, computed by the SERVER and
    // shown beside the field — the guard against typing the difference, which no
    // validator can distinguish from a correct total.
    await screen.findByText(`${REF} credits ₹2,500.00 today`);
    // Said on the notice, on the field label, on its hint and on the outstanding-step
    // line. Collapsed whitespace, because the sentence wraps across JSX nodes and a
    // literal match would pin the indentation rather than the words.
    const said = document.body.textContent?.replace(/\s+/g, " ") ?? "";
    expect(said).toContain("total the bank moved, not the difference");
    expect(said).toContain("Total the bank moved (₹)");
    expect(said).toContain("not the 45000.00 that is missing");
  });

  it("reads a repeated restatement as ALREADY RESTATED, not as a second credit", async () => {
    await render({
      [`POST ${RESTATE_PATH}`]: restatement({ recorded: false }),
    });

    await fillRestatement(REF, "50000.00");
    fireEvent.click(restateButton());

    await screen.findByText("Already restated. Nothing was credited");
    expect(document.body.textContent).toContain("no second entry was written");
    expect(document.body.textContent).toContain("has not been credited twice");
    // NOT a failure, and NOT a fresh credit — the belief that causes the damage.
    expect(screen.queryByRole("alert")).toBeNull();
    expect(document.body.textContent).not.toContain("Restated: ₹");
  });

  it("keeps the button dead until the payment, both totals and the reason are in", async () => {
    await render();

    await openAct("A payment was for more than we recorded");
    // The consequences are stated before anything is chosen, not revealed by filling in.
    expect(
      await screen.findByText(/This one cannot be undone either/),
    ).toBeDefined();
    expect(restateButton().disabled).toBe(true);
    expect(
      screen.getByText(/Pick the payment that was under-recorded/),
    ).toBeDefined();

    fireEvent.change(screen.getByLabelText("Payment to restate"), {
      target: { value: REF },
    });
    expect(restateButton().disabled).toBe(true);
    expect(
      screen.getByText(/Enter the TOTAL the bank moved, not the difference/),
    ).toBeDefined();

    fireEvent.change(screen.getByLabelText("Total the bank moved (₹)"), {
      target: { value: "50000.00" },
    });
    expect(restateButton().disabled).toBe(true);
    expect(screen.getByText(/Type the total a second time/)).toBeDefined();

    // A near miss — a dropped zero, which on this field is ₹45,000 of real money.
    fireEvent.change(screen.getByLabelText("Type the total again"), {
      target: { value: "5000.00" },
    });
    expect(restateButton().disabled).toBe(true);
    expect(screen.getByText(/These two do not match/)).toBeDefined();

    fireEvent.change(screen.getByLabelText("Type the total again"), {
      target: { value: "50000.00" },
    });
    expect(restateButton().disabled).toBe(true);
    expect(
      screen.getByText(/Say why\. It is stored on the entry/),
    ).toBeDefined();

    fireEvent.change(
      screen.getByLabelText("Why this was under-recorded (required)"),
      {
        target: { value: "the statement shows more" },
      },
    );
    expect(restateButton().disabled).toBe(false);
  });

  it("refuses a malformed total before the click, without parsing it", async () => {
    await render();

    await fillRestatement(REF, "₹50,000");
    expect(
      screen.getByText(/The total the bank moved — not the difference/),
    ).toBeDefined();
    expect(restateButton().disabled).toBe(true);
  });

  it("renders the server's refusal and keeps the draft", async () => {
    // The refusal an operator who typed the DIFFERENCE actually meets, once the payment
    // has been restated once. The message has to be legible and the values have to
    // survive it, because the fix is one field.
    await render({
      [`POST ${RESTATE_PATH}`]: problem(422, {
        type: "https://calevate.tech/problems/restatement_not_an_increase",
        title: "Request rejected by a business rule",
        detail:
          "That reference already credits ₹50000.00, and this restates it to ₹47500.00.",
        kind: "business_rule",
        remediation:
          "Send the TOTAL the bank moved, not the difference — the amount to credit is worked out here.",
      }),
    });

    await fillRestatement(REF, "47500.00");
    fireEvent.click(restateButton());

    await screen.findByText(/That reference already credits ₹50000.00/);
    expect(document.body.textContent).toContain("not the difference");
    expect(
      (screen.getByLabelText("Total the bank moved (₹)") as HTMLInputElement)
        .value,
    ).toBe("47500.00");
  });

  it("says so plainly when there is no payment to restate", async () => {
    // A restatement repairs a payment we already recorded; it never invents one, which
    // is one of the two things standing in for a numeric ceiling on this route.
    await render({
      [CREDITS_READ]: credits({
        balance_inr: "0.00",
        is_low: true,
        entries: [],
        payments: [],
      }),
    });

    await openAct("A payment was for more than we recorded");
    await screen.findByText(/No payment has been recorded on this wallet/);
    expect(screen.queryByLabelText("Payment to restate")).toBeNull();
    expect(document.body.textContent).toContain("it never creates one");
  });

  it("disables the restatement, with its own reason, for a session that may not make it", async () => {
    await render({
      [ADMIN_ME_PATH]: { ...ME, permissions: ["org:read", "billing:read"] },
    });

    await openAct("A payment was for more than we recorded");
    await screen.findByLabelText("Payment to restate");
    expect(restateButton().disabled).toBe(true);
    expect(
      (screen.getByLabelText("Payment to restate") as HTMLSelectElement)
        .disabled,
    ).toBe(true);
    // One sentence PER control, so it is never ambiguous which button is explained.
    expect(
      screen.getByText(/restate a payment on this client's wallet/),
    ).toBeDefined();
  });

  it("withholds the restatement with the other forms when the ledger could not be read", async () => {
    await render({
      [CREDITS_READ]: problem(503, {
        title: "Upstream unavailable",
        retryable: true,
      }),
    });

    await screen.findByText(
      "We could not read this wallet, so nothing can be credited to it here",
    );
    expect(screen.queryByLabelText("Payment to restate")).toBeNull();
  });

  it("shows one line per bank transfer, and marks the one that took two rows", async () => {
    // The property the annotated-reference workaround destroyed: a restated payment is
    // two ledger rows and ONE line here, which is what keeps the reference usable as the
    // thing a reconciliation keys on.
    const restated = entry({
      id: "0192f0aa-5555-7000-8000-0000000000d2",
      delta_inr: "47500.00",
      ref: `restated:${REF}:50000.00`,
      balance_after_inr: "50000.00",
      reversible_inr: "47500.00",
    });
    await render({
      [CREDITS_READ]: credits({
        balance_inr: "50000.00",
        entries: [restated, entry()],
        payments: [payment({ credited_inr: "50000.00", entries: 2 })],
      }),
    });

    // Two rows on the ledger…
    expect((await screen.findAllByText(`restated:${REF}:50000.00`)).length).toBe(1);
    // …and one line on the payments view.
    await showView("Payments");
    await screen.findByText("Payments — one line per bank transfer");
    expect(document.body.textContent).toContain("2 — restated");
    expect(document.body.textContent).toContain("₹50,000.00");
  });

  it("routes an under-credit to this panel and refuses the annotated reference by name", async () => {
    await render();

    await screen.findByText("If a credit was wrong");
    expect(document.body.textContent).toContain("TOO LITTLE was credited");
    expect(document.body.textContent).toContain(
      "A payment was for more than we recorded",
    );
    // The workaround is named and refused, because "do not do X" only works when X is
    // spelled out — an operator who has not read this invents exactly that string.
    expect(document.body.textContent).toContain("UTR-123-part2");
    expect(document.body.textContent).toContain(
      "two payments where the bank shows one",
    );
  });
});

/**
 * CREDIT LOTS ON THE ADMIN WALLET (D-547).
 *
 * What these pin, worst consequence first:
 *
 * 1. **A restatement must be seen NOT to move the rates.** It is the one write on this
 *    screen that touches an existing lot, and the promise the client bought is that a
 *    purchase keeps the rates it was sold at. A console that showed the totals moving and
 *    said nothing about the rates leaves an operator unable to tell a client the truth.
 * 2. **A lot list that was not sent renders as "not sent", never as "no lots" or ₹0 rates.**
 *    A wallet's rates are what its minutes cost; a defaulted zero would read as free
 *    minutes, and an empty list would read as a client with nothing to spend.
 * 3. **Re-pricing a lot is bound to that lot.** The confirmation is the lot's own id, so a
 *    confirmation typed for one purchase cannot re-price another, and the step-up header
 *    carries the same binding to the server.
 * 4. **The vendor is named beside the tier**, for the reason the ops console names it: the
 *    operator answering "why is their Studio minute ₹8" has to connect that rate to the
 *    Cartesia invoice they attested.
 */

const LOT = "0192f0aa-5555-7000-8000-0000000000e1";

function lot(over: Partial<CreditLot> = {}): CreditLot {
  return {
    lot_id: LOT,
    source: "topup",
    pack_id: "starter",
    override_of_pack_id: null,
    credits_total: "2000.00",
    credits_remaining: "1200.00",
    clear_inr_per_min: "5.0000",
    studio_inr_per_min: "8.0000",
    clear_label: "Clear",
    studio_label: "Studio",
    opened_at: "2026-08-12T05:30:00Z",
    closed_at: null,
    ...over,
  };
}

const OVERRIDE_PACKS: OverridePack[] = [
  {
    pack_id: "pro",
    amount_inr: "25000.00",
    clear_inr_per_min: "4.6000",
    studio_inr_per_min: "6.2500",
  },
];

/** The wallet read, with a lot on it. `credits()` already carries the two REQUIRED lists. */
function walletWithLots(over: Partial<Credits> = {}): Credits {
  return {
    ...credits(),
    lots: [lot()],
    override_packs: OVERRIDE_PACKS,
    ...over,
  };
}

describe("what the balance is made of", () => {
  it("lists each lot with both rates, both rungs and the client's own words for them", async () => {
    await render({ [CREDITS_READ]: walletWithLots() });

    await showView("Lots");
    await screen.findByText("Credit lots — what the balance is made of");
    expect(document.body.textContent).toContain("₹1,200.00 left of ₹2,000.00");
    // Named by RUNG, not vendor (D-687): which company speaks a rung depends on the engine.
    // The rate is the RUNG's and is frozen on the lot whoever speaks it.
    expect(document.body.textContent).toContain("Clear ₹5.0000/min");
    expect(document.body.textContent).toContain("Studio ₹8.0000/min");
    // The promise, stated where the lots are listed.
    expect(document.body.textContent).toContain("never its rates");
  });

  it("says a wallet with no open lot has none, and invents no rates for it", async () => {
    // REWRITTEN when `CreditsOut.lots` became required. The case this used to cover — an
    // API that published no lots at all — is no longer expressible: the field is on the
    // wire and the compiler will not let a fixture omit it. What remains is the real
    // emptiness, and the assertion that matters is unchanged: no invented ₹0.0000 rate.
    await render();

    await showView("Lots");
    await screen.findByText("No open lots");
    expect(document.body.textContent).not.toContain("₹0.0000/min");
  });

  it("names the lot a payment opened, with the rates frozen onto it", async () => {
    await render({
      [CREDITS_READ]: walletWithLots(),
      [`POST ${CREDITS_PATH}`]: {
        ...result(),
        lot: lot({ credits_total: "2500.10" }),
      },
    });

    await fillTopUp("UTR-900042", "2500.10");
    submit();

    await screen.findByText(/Recorded: ₹2,500.10 credited/);
    expect(document.body.textContent).toContain("It opened lot");
    expect(document.body.textContent).toMatch(/₹2,500\.10 at Clear/);
    expect(document.body.textContent).toContain("Those rates are frozen on it");
  });

  it("opens the form again without the last payment's receipt above it", async () => {
    await render({ [`POST ${CREDITS_PATH}`]: result() });

    await fillTopUp("UTR-900042", "2500.10");
    submit();
    await screen.findByText(/Recorded: ₹2,500.10 credited/);

    fireEvent.click(screen.getAllByRole("button", { name: "Close" })[0]!);
    await openAct("Record a payment");
    await screen.findByLabelText("Bank reference (UTR / RRN)");
    expect(screen.queryByText(/Recorded: ₹2,500.10 credited/)).toBeNull();
  });

  it("names credit we gave in words, and filters the ledger to it", async () => {
    await render({
      [CREDITS_READ]: credits({
        entries: [entry({ id: "0192f0aa-9999-7000-8000-0000000000c1", reason: "grant", ref: "goodwill" }), entry()],
      }),
    });

    expect(await screen.findByText("Credit we gave")).toBeTruthy();
    const rows = screen.getAllByRole("row").length;
    fireEvent.click(screen.getByRole("button", { name: "Given" }));
    await waitFor(() => expect(screen.getAllByRole("row").length).toBeLessThan(rows));
    expect(screen.getByText("Credit we gave")).toBeTruthy();
  });

  it("says a restatement moved the totals and left the rates alone", async () => {
    await render({
      [CREDITS_READ]: walletWithLots(),
      [`POST ${RESTATE_PATH}`]: {
        ...restatement(),
        lot: lot({ credits_total: "50000.00", credits_remaining: "48200.00" }),
        lot_shortfall_inr: null,
      },
    });

    await fillRestatement(REF, "50000.00");
    fireEvent.click(restateButton());

    await screen.findByText(/Restated: ₹47,500.00 credited/);
    // THE REGRESSION THIS TEST EXISTS FOR: the rates sentence, in the words that make the
    // promise checkable at the moment it is kept.
    expect(document.body.textContent).toContain(
      "a restatement moves totals, never rates",
    );
    expect(document.body.textContent).toContain("Clear ₹5.0000/min");
  });

  it("states the overdraft a downward restatement could not absorb", async () => {
    await render({
      [CREDITS_READ]: walletWithLots(),
      [`POST ${RESTATE_PATH}`]: {
        ...restatement(),
        lot: lot({ credits_total: "8000.00", credits_remaining: "0.00" }),
        lot_shortfall_inr: "1000.00",
      },
    });

    await fillRestatement(REF, "50000.00");
    fireEvent.click(restateButton());

    await screen.findByText(/Restated: ₹47,500.00 credited/);
    expect(document.body.textContent).toContain(
      "₹1,000.00 of the correction was more than the lot",
    );
    expect(document.body.textContent).toContain(
      "repays that before it opens a new lot",
    );
  });
});

describe("selling a lot at another pack's rates", () => {
  it("sends the pack, the reason and a step-up bound to the lot", async () => {
    const { calls } = await render({
      [CREDITS_READ]: walletWithLots(),
      [`POST /v1/admin/tenants/${TENANT}/credit-lots/${LOT}/override`]: {
        ok: true,
      },
    });

    await openAct("Sell a lot at another pack's rates");
    await screen.findByText("Sell a lot at another pack's rates");
    fireEvent.change(screen.getByLabelText(/Which lot/), {
      target: { value: LOT },
    });
    fireEvent.change(screen.getByLabelText(/Sell it at/), {
      target: { value: "pro" },
    });
    fireEvent.change(screen.getByLabelText(/^Reason/), {
      target: { value: "founding-client promotion" },
    });
    fireEvent.change(screen.getByLabelText(/Type the lot id to confirm/), {
      target: { value: LOT },
    });
    fireEvent.click(
      screen.getByRole("button", { name: /^Re-price this lot$/ }),
    );

    await waitFor(() => {
      const write = calls.find(
        (call) => call.method === "POST" && call.path.includes("/override"),
      );
      expect(write).toBeDefined();
      expect(write?.body).toContain('"pack_id":"pro"');
      expect(write?.headers["X-Confirm-Action"]).toBe(
        `override_lot_rates:${LOT}`,
      );
    });
  });

  it("holds the write until the lot's own id is typed, and clears it when the lot changes", async () => {
    await render({
      [CREDITS_READ]: walletWithLots({
        lots: [lot(), lot({ lot_id: `${LOT}9` })],
      }),
    });

    await openAct("Sell a lot at another pack's rates");
    await screen.findByText("Sell a lot at another pack's rates");
    const button = () =>
      screen.getByRole("button", {
        name: /^Re-price this lot$/,
      }) as HTMLButtonElement;
    fireEvent.change(screen.getByLabelText(/Which lot/), {
      target: { value: LOT },
    });
    fireEvent.change(screen.getByLabelText(/Sell it at/), {
      target: { value: "pro" },
    });
    fireEvent.change(screen.getByLabelText(/^Reason/), {
      target: { value: "promo" },
    });
    expect(button().disabled).toBe(true);

    fireEvent.change(screen.getByLabelText(/Type the lot id to confirm/), {
      target: { value: LOT },
    });
    expect(button().disabled).toBe(false);

    // Changing the lot must CLEAR the confirmation, not merely fail to match it: a box
    // still holding another purchase's id, beside a dead button, reads as a bug in the
    // button rather than as a confirmation that no longer applies.
    fireEvent.change(screen.getByLabelText(/Which lot/), {
      target: { value: `${LOT}9` },
    });
    expect(
      (screen.getByLabelText(/Type the lot id to confirm/) as HTMLInputElement)
        .value,
    ).toBe("");
    expect(button().disabled).toBe(true);
  });

  it("offers no re-pricing at all when the pack ladder is empty", async () => {
    await render({
      [CREDITS_READ]: walletWithLots({ override_packs: [] }),
    });

    await showView("Lots");
    await screen.findByText("Credit lots — what the balance is made of");
    expect(
      screen.queryByRole("button", { name: /^Re-price this lot$/ }),
    ).toBeNull();
    expect(document.body.textContent).toContain(
      "re-pricing a client's minutes blind",
    );
  });
});
