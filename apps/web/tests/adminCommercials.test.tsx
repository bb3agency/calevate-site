import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { formatDateLong, todayIST } from "@/components/arc/ist-dates";
import { useCopilotSurfaceHolder } from "@/lib/copilot/registry";

import { ADMIN_ME_PATH, type AdminMe } from "@/app/admin/access";
import CommercialsPage from "@/app/admin/tenants/[tenantId]/commercials/page";
import type { TenantSummary } from "@/lib/api/admin";
import {
  commercialTermsPath,
  type CommercialTerms,
  type PlanRow,
} from "@/lib/api/commercials";
import type { Routes } from "./harness";

import { noReply, problem } from "./harness";
import { renderAdminRoute, routeParams } from "./adminRoute";

/**
 * Commercials — the screen behind the numbers on the invoice.
 *
 * `plans` had NO writer in this product: every figure the invoice printed rested on a
 * row somebody had inserted by hand against production. What the tests pin, worst first:
 *
 * 1. **A failed read must never render as "no commercial terms".** That sentence is also
 *    a REAL state with a real remedy, so §52's rule bites hardest here: an operator who
 *    reads it over a 503 sets a price for an account that already has one, and the write
 *    they make supersedes a spend ceiling nobody could see.
 * 2. **The absence, when it IS the absence, is stated plainly** — not as ₹0, not as an
 *    empty panel. Onboarding deliberately seeds no plan row.
 * 3. **Money is never re-derived on the screen.** Fees are formatted from the API's
 *    digits; a RATE is printed unrounded, because ₹7.1250 shown as ₹7.12 breaks the
 *    invoice's own arithmetic in our favour.
 * 4. **The dangerous direction announces itself and carries its confirmation.** Raising
 *    or removing a spend ceiling is a superadmin action with a step-up header bound to
 *    the tenant; tightening one is ordinary work and must not ask for either.
 * 5. **No default is invented for the value-tier rate**, which is an open founder
 *    decision — the field ships empty and stays empty.
 */

const TENANT = "0192f0aa-7777-7000-8000-0000000000c1";
const TENANT_PATH = `/v1/admin/tenants/${TENANT}`;
const TERMS_PATH = commercialTermsPath(TENANT);
const CONFIRMATION = `raise_spend_ceiling:${TENANT}`;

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
  user_id: "0192f0aa-7777-7000-8000-0000000000c2",
  role: "operator",
  permissions: ["org:read", "billing:read", "admin:tenants"],
};

function plan(over: Partial<PlanRow> = {}): PlanRow {
  return {
    id: "0192f0aa-7777-7000-8000-0000000000c3",
    setup_fee_inr: "5000.0000",
    monthly_fee_inr: "9999.0000",
    included_minutes: 100,
    overage_rate_inr: "7.1250",
    // BOTH SPELLINGS, because that is what the wire carries for one release (hard rule 8
    // step 1, D-558): `overage_rate_second_inr` is the name, `overage_rate_value_inr` is
    // deprecated and carries the identical figure.
    overage_rate_second_inr: null,
    overage_rate_value_inr: null,
    // D-455: what this client pays extra, per minute, for a model THEY chose.
    llm_model_surcharge_inr: null,
    hard_cap_minutes: 500,
    hard_cap_spend_inr: "20000.0000",
    client_cap_minutes: null,
    client_cap_spend_inr: null,
    concurrency_ceiling: 10,
    effective_from: null,
    effective_to: null,
    created_at: "2026-08-01T05:00:00Z",
    states_pricing: true,
    // D-469: the margin of this bundle's rates at our cost floor, as the server computes
    // it. ₹9,999 for 100 minutes is ₹99.99/min committed — (99.99 − 3.70) / 99.99 —
    // and the ₹7.1250 overage keeps (7.125 − 3.70) / 7.125. Both clear the 20% target, so
    // nothing is flagged; the figures are the server's strings, never parsed here.
    margin: {
      effective_committed_rate_inr_per_min: "99.99",
      committed_gross_margin: "0.9631",
      overage_rate_inr_per_min: "7.1250",
      overage_gross_margin: "0.4807",
      below_target_margin: [],
      min_gross_margin: "0.20",
      cost_floor_inr_per_min: "3.70",
      // WHICH SPEAKING RATE THAT FLOOR IS STRUCK AT (D-557) — this panel is a REFUSAL
      // surface, so it is deliberately the frozen assumed basis and says so.
      cost_floor_basis:
        "assumed 540 chars/call-min (TRD 10.1, unmeasured - pilot gate 12)",
    },
    ...over,
  };
}

function terms(over: Partial<CommercialTerms> = {}): CommercialTerms {
  const inEffect = over.in_effect === undefined ? plan() : over.in_effect;
  return {
    tenant_id: TENANT,
    state: "set",
    in_effect: inEffect,
    history: inEffect ? [inEffect] : [],
    loosening_confirmation: CONFIRMATION,
    ...over,
  };
}

function render(routes: Partial<Routes> = {}) {
  return renderAdminRoute(
    <CommercialsPage params={routeParams({ tenantId: TENANT })} />,
    {
      [TENANT_PATH]: tenant(),
      [ADMIN_ME_PATH]: ME,
      [TERMS_PATH]: terms(),
      [`${TENANT_PATH}/platform-fee`]: noReply(),
      ...routes,
    },
  );
}

/**
 * The terms form opens in a drawer over the agreement it would supersede (D-661), from the
 * page's "Agree new terms". Its own submit is still "Record new terms".
 */
async function renderWithTerms(routes: Partial<Routes> = {}) {
  const rendered = await render(routes);
  fireEvent.click(await screen.findByRole("button", { name: "Agree new terms" }));
  return rendered;
}

/**
 * Picks an IST day and time in one of the form's date-time fields, as an operator does:
 * open the day picker, page from this month to the target one, choose the day, type the
 * time. The month count is taken from `todayIST()` so the walk does not depend on the
 * day the suite runs.
 */
async function pickIstMoment(field: RegExp, day: string, time: string) {
  const group = await screen.findByRole("group", { name: field });
  fireEvent.click(within(group).getByRole("button", { name: "Day" }));
  const [year, month] = day.split("-").map(Number);
  const [thisYear, thisMonth] = todayIST().split("-").map(Number);
  let steps = (year - thisYear) * 12 + (month - thisMonth);
  for (; steps > 0; steps -= 1) fireEvent.click(await screen.findByRole("button", { name: "Next month" }));
  for (; steps < 0; steps += 1) fireEvent.click(await screen.findByRole("button", { name: "Previous month" }));
  fireEvent.click(await screen.findByRole("button", { name: new RegExp(formatDateLong(day)) }));
  fireEvent.change(within(group).getByLabelText("Time"), { target: { value: time } });
}

describe("the commercials screen", () => {
  it("withholds the form entirely when the current agreement could not be read", async () => {
    await render({
      [TERMS_PATH]: problem(503, {
        title: "Upstream unavailable",
        detail: "We could not read this client's commercial terms.",
        retryable: true,
      }),
    });

    await screen.findByText(
      "Cannot record terms while the current agreement is unreadable",
    );
    expect(
      screen.queryByRole("button", { name: /Agree new terms|Record new terms/ }),
    ).toBeNull();
    // The one sentence that must NOT appear over a failed read: it is also a real state.
    expect(document.body.textContent).not.toContain("No commercial terms set");
    expect(document.body.textContent).not.toContain("₹0");
  });

  it("states the absence of terms as a state to resolve, not as a zero", async () => {
    await render({
      [TERMS_PATH]: terms({ state: "none", in_effect: null, history: [] }),
    });

    await screen.findByText("No commercial terms set");
    expect(document.body.textContent).toContain("invoiced nothing");
    expect(document.body.textContent).toContain(
      "no spend ceiling stops their dialling",
    );
    // The form is still offered — this is the screen that fixes it.
    expect(
      screen.getByRole("button", { name: /Agree new terms/ }),
    ).toBeDefined();
  });

  it("prints a lapsed window as a misconfiguration rather than as no terms", async () => {
    await render({
      [TERMS_PATH]: terms({
        state: "lapsed",
        in_effect: null,
        history: [plan({ effective_to: "2026-08-01T00:00:00Z" })],
      }),
    });

    await screen.findByText("Terms have lapsed");
    expect(document.body.textContent).toContain(
      "end date was set with no successor",
    );
  });

  it("formats a fee and leaves a rate unrounded", async () => {
    await render();

    await screen.findByText("In effect now");
    expect(document.body.textContent).toContain("₹9,999.00");
    // The invoice multiplies by this number; ₹7.12 would break `qty x unit = amount`.
    expect(document.body.textContent).toContain("₹7.1250");
  });

  it("offers no retainer terms — every client buys prepaid credits (D-707)", async () => {
    await renderWithTerms();

    await screen.findByLabelText(/AI model surcharge/);
    expect(screen.queryByLabelText(/Second overage rate/)).toBeNull();
    expect(screen.queryByLabelText(/Included minutes/)).toBeNull();
    expect(screen.queryByLabelText(/Setup fee/)).toBeNull();
  });

  it("refuses a minute figure it cannot read instead of recording it as none", async () => {
    // `Number("50 000")` is NaN, which JSON sends as null: a first minute ceiling of
    // "50 000" would have been recorded as no ceiling at all.
    const { calls } = await renderWithTerms({ [TERMS_PATH]: terms({ in_effect: null, state: "none" }) });

    fireEvent.change(await screen.findByLabelText(/Minute ceiling/), { target: { value: "50 000" } });
    fireEvent.click(screen.getByRole("button", { name: /Record new terms/ }));

    expect((await screen.findAllByText(/whole number in digits only/i)).length).toBe(1);
    expect(screen.getByLabelText(/Minute ceiling/).getAttribute("aria-invalid")).toBe("true");
    expect(calls.some((call) => call.method === "POST")).toBe(false);
  });

  it("records a tightened ceiling with no confirmation header", async () => {
    const { calls } = await renderWithTerms({
      [`POST ${TERMS_PATH}`]: {
        plan_id: "p",
        changed: true,
        superseded_plan_id: null,
        state: "set",
      },
    });

    const cap = (await screen.findByLabelText(
      /Spend ceiling/,
    )) as HTMLInputElement;
    fireEvent.change(cap, { target: { value: "10000.00" } });
    fireEvent.click(screen.getByRole("button", { name: /Record new terms/ }));

    await waitFor(() => {
      expect(
        calls.some(
          (call) => call.method === "POST" && call.path === TERMS_PATH,
        ),
      ).toBe(true);
    });
    const post = calls.find(
      (call) => call.method === "POST" && call.path === TERMS_PATH,
    );
    expect(post?.headers["X-Confirm-Action"]).toBeUndefined();
    expect(JSON.parse(post?.body ?? "{}").hard_cap_spend_inr).toBe("10000.00");
  });

  it("opens for another agreement without the last one's receipt", async () => {
    await renderWithTerms({
      [`POST ${TERMS_PATH}`]: { plan_id: "p", changed: true, superseded_plan_id: null, state: "set" },
    });
    fireEvent.change(await screen.findByLabelText(/Spend ceiling/), { target: { value: "10000.00" } });
    fireEvent.click(screen.getByRole("button", { name: /Record new terms/ }));
    await screen.findByText(/Recorded as a new dated agreement/);

    fireEvent.click(screen.getAllByRole("button", { name: "Close" })[0]!);
    fireEvent.click(await screen.findByRole("button", { name: "Agree new terms" }));
    await screen.findByLabelText(/Spend ceiling/);
    expect(screen.queryByText(/Recorded as a new dated agreement/)).toBeNull();
  });

  it("warns before a raise and sends the confirmation bound to THIS tenant", async () => {
    const { calls } = await renderWithTerms({
      [`POST ${TERMS_PATH}`]: {
        plan_id: "p",
        changed: true,
        superseded_plan_id: "q",
        state: "set",
      },
    });

    const cap = (await screen.findByLabelText(
      /Spend ceiling/,
    )) as HTMLInputElement;
    fireEvent.change(cap, { target: { value: "90000.00" } });

    await waitFor(() => {
      expect(document.body.textContent).toContain("Only a superadmin can do this");
    });
    expect(document.body.textContent).toContain("spend ceiling");

    fireEvent.click(screen.getByRole("button", { name: /Record new terms/ }));
    await waitFor(() => {
      expect(
        calls.some(
          (call) => call.method === "POST" && call.path === TERMS_PATH,
        ),
      ).toBe(true);
    });
    const post = calls.find(
      (call) => call.method === "POST" && call.path === TERMS_PATH,
    );
    expect(post?.headers["X-Confirm-Action"]).toBe(CONFIRMATION);
    // The admin session, never the impersonating one: `admin:tenants` is a MUTATING
    // permission and D-22 refuses those to an acting-as session.
    expect(post?.headers["X-Impersonate-Org"]).toBeUndefined();
  });

  it("treats REMOVING a ceiling as the same dangerous direction as raising it", async () => {
    await renderWithTerms();

    const cap = (await screen.findByLabelText(
      /Spend ceiling/,
    )) as HTMLInputElement;
    fireEvent.change(cap, { target: { value: "" } });

    await waitFor(() => {
      expect(document.body.textContent).toContain("Only a superadmin can do this");
    });
  });

  it("reports an unchanged write as unchanged instead of claiming a new agreement", async () => {
    await renderWithTerms({
      [`POST ${TERMS_PATH}`]: {
        plan_id: "p",
        changed: false,
        superseded_plan_id: null,
        state: "set",
      },
    });

    fireEvent.click(
      await screen.findByRole("button", { name: /Record new terms/ }),
    );

    await waitFor(() => {
      expect(document.body.textContent).toContain("already the terms in effect");
    });
    expect(document.body.textContent).toContain("Nothing was changed.");
  });

  /**
   * WHEN THE TERMS TAKE EFFECT IS AN INSTANT, AND IT MUST NOT MOVE WITH THE OPERATOR.
   *
   * These two fields decide the moment a rate card, an included-minutes allowance and a
   * hard spend cap start applying, and the history table right beneath them reads the
   * result back with `formatIST`. They were parsed with `new Date(<datetime-local>)`,
   * which is the VIEWER's clock — the exact defect `components/ui.tsx::formatISTInput`
   * documents at length and which `campaigns.ts::scheduleStartAt` writes the offset in to
   * avoid. So an operator on a laptop still set to a US zone typed 09:00 meaning IST, saw
   * 09:00 read back as IST, and had recorded a billing boundary hours away from the one
   * they agreed. D-22's view-as makes a non-IST machine a real session, not a hypothetical.
   *
   * `TZ` is forced rather than assumed because the property under test is precisely "the
   * answer does not move with the viewer" — asserting it in one zone would pass on the
   * old code wherever CI happened to be running.
   */
  it("sends the effective window as IST, whatever zone the operator's machine is in", async () => {
    const originalTz = process.env.TZ;
    try {
      for (const zone of ["UTC", "America/Los_Angeles", "Pacific/Auckland"]) {
        // One mounted form per iteration: RTL's auto-cleanup is per TEST, so without
        // this the second zone's `getByLabelText` sees two of every field.
        cleanup();
        process.env.TZ = zone;
        const { calls } = await renderWithTerms({
          [`POST ${TERMS_PATH}`]: {
            plan_id: "p",
            changed: true,
            superseded_plan_id: null,
            state: "set",
          },
        });

        await pickIstMoment(/In effect from/, "2026-09-01", "09:00");
        await pickIstMoment(/Until/, "2026-12-31", "23:59");
        fireEvent.click(
          screen.getByRole("button", { name: /Record new terms/ }),
        );

        await waitFor(() => {
          expect(
            calls.some((c) => c.method === "POST" && c.path === TERMS_PATH),
          ).toBe(true);
        });
        const body = JSON.parse(
          calls.find((c) => c.method === "POST" && c.path === TERMS_PATH)
            ?.body ?? "{}",
        );
        // 09:00 IST === 03:30Z, and 23:59 IST === 18:29Z the same day.
        expect(body.effective_from, `effective_from in ${zone}`).toBe(
          "2026-09-01T03:30:00.000Z",
        );
        expect(body.effective_to, `effective_to in ${zone}`).toBe(
          "2026-12-31T18:29:00.000Z",
        );
      }
    } finally {
      if (originalTz === undefined) delete process.env.TZ;
      else process.env.TZ = originalTz;
    }
  });

  it("says on the label that the window is IST, since the field cannot carry a zone", async () => {
    await renderWithTerms();
    await screen.findByRole("group", { name: /In effect from \(IST\)/ });
    await screen.findByRole("group", { name: /Until \(IST\)/ });
    // The doctrine in `components/ui.tsx` is explicit that the label is part of the
    // contract: a field quietly meaning something other than the machine's clock, with
    // nothing on screen saying so, is worse than the bug it fixes.
    expect(document.body.textContent).toContain("India time");
  });

  it("disables the write, with its reason, for a session that may not make it", async () => {
    await renderWithTerms({
      [ADMIN_ME_PATH]: { ...ME, permissions: ["org:read", "billing:read"] },
    });

    const button = (await screen.findByRole("button", {
      name: /Record new terms/,
    })) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    expect(screen.getByText(/record commercial terms/)).toBeDefined();
  });
});

/**
 * What the screen ASSISTANT is told about the terms in effect — and the one figure it was
 * told wrong.
 *
 * ⚠ The fact string read `${inEffect.included_minutes ?? 0} minutes included`, twenty
 * lines below a panel whose own comment says "an absent allowance and an allowance of zero
 * are different terms". The panel was right and the fact was not, so an operator who asked
 * the assistant instead of reading the table was told a client had a 0-minute allowance
 * when nobody had agreed one — a commercial term asserted by a `??`.
 */
function CopilotProbe({ seen }: { seen: { facts: string[] } }) {
  const holder = useCopilotSurfaceHolder();
  if (holder) {
    seen.facts = holder.read().facts?.map((fact) => String(fact.value)) ?? [];
  }
  return null;
}

async function renderWithProbe(seen: { facts: string[] }, over: Partial<CommercialTerms>) {
  return renderAdminRoute(
    <>
      <CommercialsPage params={routeParams({ tenantId: TENANT })} />
      <CopilotProbe seen={seen} />
    </>,
    {
      [TENANT_PATH]: tenant(),
      [ADMIN_ME_PATH]: ME,
      [TERMS_PATH]: terms(over),
      [`${TENANT_PATH}/platform-fee`]: noReply(),
    },
  );
}

describe("the terms the assistant is told about", () => {
  it("does not report an unstated minute ceiling as zero minutes", async () => {
    const seen = { facts: [] as string[] };
    await renderWithProbe(seen, { in_effect: plan({ hard_cap_minutes: null }) });

    await waitFor(() => expect(seen.facts.length).toBeGreaterThan(0));
    const fact = seen.facts.join(" ");
    expect(fact).toContain("no minute ceiling");
    expect(fact).not.toContain("minute ceiling 0");
  });

  it("reports a real ceiling as the number it is", async () => {
    const seen = { facts: [] as string[] };
    await renderWithProbe(seen, { in_effect: plan({ hard_cap_minutes: 100 }) });

    await waitFor(() => expect(seen.facts.length).toBeGreaterThan(0));
    expect(seen.facts.join(" ")).toContain("minute ceiling 100");
  });
});
