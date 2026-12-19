import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ADMIN_ME_PATH, type AdminMe } from "@/app/admin/access";
import TenantNumbersPage from "@/app/admin/tenants/[tenantId]/numbers/page";
import type { TenantSummary } from "@/lib/api/admin";
import { NUMBER_ACCOUNTS_PATH, type NumberAccount, type TenantNumberCost } from "@/lib/api/numbers";

import { callLinesRoute } from "./fixtures/sharedReads";
import { type Routes } from "./harness";
import { renderAdminRoute, routeParams } from "./adminRoute";

/**
 * THE NUMBERS SCREEN — the console half of D-576.
 *
 * The defect this file pins: `phone_numbers.agent_id` had exactly one writer and it was
 * the INSERT, so every number on this platform was attached to nobody — and no screen in
 * either console said so or could change it. The only place a number could be recorded at
 * all was `CampaignSetup`, a panel about CAMPAIGNS, with the series selector preselected
 * to `160`; an operator onboarding an inbound-only client was sent there, with a DLT class
 * already chosen for them, to do the one step that makes the phone ring.
 *
 * Four claims, each of which was false before this change:
 *
 * 1. A number with no agent SAYS SO, in words an operator can act on, on its own row.
 * 2. The picker is on that row and posts to the attach route.
 * 3. Detaching is offered as an ordinary choice ("Nobody"), because it is the only way out
 *    of a wrong attachment — `release_number` refuses a client-owned connection and
 *    `phone_numbers.e164` is globally UNIQUE.
 * 4. Adding a number is on THIS screen: one we already hold, a new one, or, where numbers live
 *    in the client's own workspace, one recorded by hand.
 */

const TENANT = "0192f0aa-7777-7000-8000-0000000000ee";
const SLUG = "attach-clinic";
const NUMBER = "0192f0aa-7777-7000-8000-000000000111";
const AGENT = "0192f0aa-7777-7000-8000-000000000222";

const TENANT_PATH = `/v1/admin/tenants/${TENANT}`;
const COSTS_PATH = `/v1/admin/numbers/tenants/${TENANT}`;
const ATTACH_PATH = `/v1/admin/tenants/${TENANT}/numbers/${NUMBER}/agent`;
const RECORD_PATH = `/v1/admin/tenants/${TENANT}/numbers`;

const SUPERADMIN: AdminMe = {
  realm: "admin",
  user_id: "0192f0aa-7777-7000-8000-0000000000cc",
  role: "superadmin",
  permissions: ["org:read", "billing:read", "admin:tenants"],
};

function number(overrides: Partial<TenantNumberCost> = {}): TenantNumberCost {
  return {
    id: NUMBER,
    e164: "+918041234567",
    series: "standard",
    dlt_status: "pending",
    provider: null,
    engine_owned: false,
    engine_linked: true,
    agent_id: null,
    agent_name: null,
    monthly_rental_usd: null,
    released: false,
    answers: false,
    usable_now: true,
    ...overrides,
  };
}

function healthy(numbers: TenantNumberCost[]): Routes {
  return {
    [ADMIN_ME_PATH]: SUPERADMIN,
    ...callLinesRoute(TENANT),
    [TENANT_PATH]: {
      id: TENANT,
      name: "Attach Clinic",
      slug: SLUG,
      status: "active",
      plan_tier: "starter",
      vertical_template: "clinic",
      leads: 0,
      calls_7d: 0,
      live_agents: 1,
      last_call_at: null,
      capped: false,
      holds: [],
    } satisfies TenantSummary,
    [COSTS_PATH]: numbers,
    [NUMBER_ACCOUNTS_PATH]: [],
    "/v1/agents": [
      {
        id: AGENT,
        name: "Front desk",
        direction: "inbound",
        status: "live",
        archived_at: null,
        language_primary: "te-IN",
        disclosure_line: "This is an AI assistant. This call is recorded.",
        ai_disclosure_line: "This is an AI assistant.",
        ai_disclosure_enabled: true,
        recording_notice_line: "This call is recorded.",
        recording_notice_enabled: true,
        caller_memory_notice_line: "I may remember you.",
        caller_memory_enabled: false,
        caller_memory_available: true,
        opening_line: "This is an AI assistant. This call is recorded.",
        truthful_answer_rule: "Always answer truthfully.",
      },
      {
        id: "0192f0aa-7777-7000-8000-000000000333",
        name: "Outbound dialler",
        direction: "outbound",
        status: "live",
        archived_at: null,
        language_primary: "te-IN",
        disclosure_line: "This is an AI assistant. This call is recorded.",
        ai_disclosure_line: "This is an AI assistant.",
        ai_disclosure_enabled: true,
        recording_notice_line: "This call is recorded.",
        recording_notice_enabled: true,
        caller_memory_notice_line: "I may remember you.",
        caller_memory_enabled: false,
        caller_memory_available: true,
        opening_line: "This is an AI assistant. This call is recorded.",
        truthful_answer_rule: "Always answer truthfully.",
      },
    ],
  };
}

/** The numbers screen also shows the client's forwarded numbers (D-746): none here. */
const NO_FORWARDING = {
  [`/v1/admin/forwarding/tenants/${TENANT}?limit=5`]: {
    lines: [],
    recent_tests: [],
    save_number_enabled: false,
    save_number_sent: 0,
  },
};

function render(routes: Routes) {
  return renderAdminRoute(
    <TenantNumbersPage params={routeParams({ tenantId: TENANT })} />,
    { ...NO_FORWARDING, ...routes },
  );
}

describe("a number nobody answers says so, and the fix is on the row", () => {
  it("states that no agent answers the number, in words, rather than showing a complete-looking row", async () => {
    await render(healthy([number()]));

    expect(
      await screen.findByText(/No agent answers this number/),
    ).toBeTruthy();
    // The consequence, not just the state — this is the sentence whose absence let a
    // publish report success over a phone that does not ring.
    expect(
      screen.getByText(/even if a publish says success/),
    ).toBeTruthy();
  });

  it("does not say 'Answered by' for a number set to an agent that nothing answers (D-1019)", async () => {
    await render(
      healthy([
        number({
          agent_id: AGENT,
          agent_name: "Front desk",
          line_name: "Bookings",
          answers: false,
          silent_reason: "Its inbound line Bookings is not live, so a call to it reaches nobody.",
        }),
      ]),
    );

    expect(await screen.findByText(/Bookings is not live/)).toBeTruthy();
    expect(screen.queryByText(/^Answered by Front desk/)).toBeNull();
  });

  it("names the line a number answers on", async () => {
    await render(
      healthy([number({ agent_id: AGENT, agent_name: "Front desk", line_name: "Bookings", answers: true })]),
    );

    expect(await screen.findByText("Answered by Front desk on the line Bookings.")).toBeTruthy();
  });

  it("offers every agent, including one that only makes calls, plus the detach choice", async () => {
    await render(healthy([number()]));

    const picker = (await screen.findByLabelText(
      "Answered by",
    )) as HTMLSelectElement;
    const options = [...picker.options].map((option) => option.textContent);
    expect(options).toContain("Front desk");
    // A number does what its agent does: one that only makes calls calls out from it.
    expect(options.some((label) => label?.includes("Outbound dialler"))).toBe(true);
    // DETACH IS AN ORDINARY CHOICE, not a hidden one: it is the only way out of a wrong
    // attachment, and before D-576 there was none at all.
    expect(options[0]).toMatch(/Nobody/);
  });

  it("posts the chosen agent to the attach route and reports what the platform was told", async () => {
    const calls: unknown[] = [];
    await render({
      ...healthy([number()]),
      [ATTACH_PATH]: (call: { body: string | null }) => {
        calls.push(JSON.parse(call.body ?? "null"));
        return {
          number_id: NUMBER,
          agent_id: AGENT,
          bound: 1,
          released: 0,
          failed: 0,
          unsupported: 0,
        };
      },
    });

    const picker = await screen.findByLabelText("Answered by");
    fireEvent.change(picker, { target: { value: AGENT } });

    await waitFor(() => expect(calls).toEqual([{ agent_id: AGENT }]));
    expect(
      await screen.findByText(
        /the voice platform now answers this number with that agent/,
      ),
    ).toBeTruthy();
  });

  it("sends null when the operator detaches, and says the platform stopped answering", async () => {
    const calls: unknown[] = [];
    await render({
      ...healthy([number({ agent_id: AGENT, agent_name: "Front desk", answers: true })]),
      [ATTACH_PATH]: (call: { body: string | null }) => {
        calls.push(JSON.parse(call.body ?? "null"));
        return {
          number_id: NUMBER,
          agent_id: null,
          bound: 0,
          released: 1,
          failed: 0,
          unsupported: 0,
        };
      },
    });

    expect(await screen.findByText("Answered by Front desk.")).toBeTruthy();
    // `findBy`, not `getBy`: the sentence above renders from the NUMBER, which is in the
    // first paint, while the picker waits on the agents query — so a synchronous lookup
    // here raced the fetch and failed on a row that was about to be correct. The sibling
    // attach case already awaited it; this one did not, and only the full-suite timing
    // made the difference visible.
    fireEvent.change(await screen.findByLabelText("Answered by"), {
      target: { value: "" },
    });

    await waitFor(() => expect(calls).toEqual([{ agent_id: null }]));
    expect(
      await screen.findByText(
        /the voice platform no longer answers this number/,
      ),
    ).toBeTruthy();
  });

  it("reports a routing the voice platform REFUSED instead of implying a phone that rings", async () => {
    await render({
      ...healthy([number()]),
      [ATTACH_PATH]: {
        number_id: NUMBER,
        agent_id: AGENT,
        bound: 0,
        released: 0,
        failed: 1,
        unsupported: 0,
      },
    });

    fireEvent.change(await screen.findByLabelText("Answered by"), {
      target: { value: AGENT },
    });

    expect(
      await screen.findByText(/the voice platform refused it/),
    ).toBeTruthy();
  });
});

async function openDrawer() {
  const add = await screen.findByRole("button", { name: "Add a number" });
  await waitFor(() => expect((add as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(add);
}

const BOLNA: NumberAccount = {
  engine: "bolna",
  label: "Bolna",
  in_use: true,
  buying_blocked: null,
  answering_blocked: null,
  rent_currency: "USD",
};
const HELD_PATH = `${NUMBER_ACCOUNTS_PATH}/bolna/held?tenant_id=${TENANT}`;
const HELD = { e164: "+918045678901", series: "standard", provider: "plivo", monthly_rental_usd: "5.00" };

describe("a number from our own account", () => {
  it("gives the client one we have, without asking which agent or typing a handle", async () => {
    const calls: unknown[] = [];
    await render({
      ...healthy([]),
      [NUMBER_ACCOUNTS_PATH]: [BOLNA],
      [HELD_PATH]: [HELD],
      [RECORD_PATH]: (call: { body: string | null }) => {
        calls.push(JSON.parse(call.body ?? "null"));
        return { id: NUMBER, e164: HELD.e164, series: "standard", dlt_status: "pending", answered_by_line: "Front desk" };
      },
    });
    await openDrawer();
    const give = (await screen.findByRole("button", { name: "Give it to Attach Clinic" })) as HTMLButtonElement;
    expect(give.disabled).toBe(true);
    fireEvent.click(screen.getByRole("radio", { name: /\+91 80456 78901/ }));
    fireEvent.click(give);
    await waitFor(() =>
      expect(calls).toEqual([
        { e164: HELD.e164, series: "standard", provider: "bolna", direction: "both" },
      ]),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("moves a number the client already has on another engine", async () => {
    const calls: unknown[] = [];
    await render({
      ...healthy([]),
      [NUMBER_ACCOUNTS_PATH]: [BOLNA],
      [HELD_PATH]: [{ ...HELD, moves: true }],
      [RECORD_PATH]: (call: { body: string | null }) => {
        calls.push(JSON.parse(call.body ?? "null"));
        return { id: NUMBER, e164: HELD.e164, series: "standard", dlt_status: "pending", answered_by_line: "Front desk" };
      },
    });
    await openDrawer();
    fireEvent.click(await screen.findByRole("radio", { name: /80456 78901/ }));
    expect(screen.getByText(/Attach Clinic has it now\. Giving it here moves it/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Move it here" }));
    await waitFor(() => expect(calls).toHaveLength(1));
  });

  it("buys a new one only after the price is confirmed", async () => {
    const calls: unknown[] = [];
    await render({
      ...healthy([]),
      [NUMBER_ACCOUNTS_PATH]: [BOLNA],
      [HELD_PATH]: [],
      "/v1/admin/numbers/available?engine=bolna": [
        { e164: "+918045678999", provider: "plivo", region: "Karnataka", locality: "Bengaluru", monthly_price_usd: "5.00" },
        { e164: "+918045678998", provider: "plivo", region: null, locality: null, monthly_price_usd: null },
      ],
      [`POST /v1/admin/numbers/tenants/${TENANT}/buy`]: (call: { body: string | null }) => {
        calls.push(JSON.parse(call.body ?? "null"));
        return {
          id: NUMBER,
          e164: "+918045678999",
          engine_number_ref: "bolna:n1",
          provider: "plivo",
          purchase_price_usd: "5.00",
          monthly_rental_usd: "5.00",
          client_inr_per_month: "700.00",
          answered_by_line: null,
        };
      },
    });
    await openDrawer();
    fireEvent.click(await screen.findByRole("button", { name: "Buy a new one" }));
    const unpriced = (await screen.findByRole("radio", { name: /78998/ })) as HTMLInputElement;
    expect(unpriced.disabled).toBe(true);
    fireEvent.click(screen.getByRole("radio", { name: /78999/ }));
    fireEvent.click(screen.getByRole("button", { name: "Buy for Attach Clinic" }));
    expect(calls).toEqual([]);
    const confirm = await screen.findByRole("dialog", { name: /^Buy / });
    expect(confirm.textContent).toContain("$5.00");
    fireEvent.click(within(confirm).getByRole("button", { name: "Buy it" }));
    await waitFor(() =>
      expect(calls).toEqual([
        {
          e164: "+918045678999",
          country: "IN",
          provider: "plivo",
          monthly_price_usd: "5.00",
          engine: "bolna",
          direction: "both",
        },
      ]),
    );
  });

  it.each([
    ["INR", "200", null, "Costs us ₹200 a month"],
    [null, "2.50", null, "Costs us 2.50 (currency not known) a month"],
    // What Plivo's console shows for the 2.50 its API states.
    ["USD", "2.50", "200", "Costs us ₹200 a month"],
  ] as const)("names the rent in the account's own currency (%s, %s)", async (rent_currency, monthly_rental_usd, monthly_rental_inr, said) => {
    await render({
      ...healthy([number({ provider: "pipecat", engine_owned: true, monthly_rental_usd, monthly_rental_inr, rent_currency })]),
      [NUMBER_ACCOUNTS_PATH]: [
        { ...BOLNA, engine: "pipecat", label: "our own call loop", rent_currency } satisfies NumberAccount,
      ],
      [`${NUMBER_ACCOUNTS_PATH}/pipecat/held?tenant_id=${TENANT}`]: [{ ...HELD, monthly_rental_usd, monthly_rental_inr }],
    });
    await openDrawer();
    expect(await screen.findByText(said)).toBeTruthy();
    expect(screen.queryByText(/\$200|₹2\.50/)).toBeNull();
  });

  it("says where a number is bought, and what stops it ringing, instead of a dead control", async () => {
    await render({
      ...healthy([]),
      [NUMBER_ACCOUNTS_PATH]: [
        {
          engine: "pipecat",
          label: "our own call loop",
          in_use: false,
          buying_blocked: "Buy the number in the Exotel dashboard. It then shows here.",
          answering_blocked: "Incoming calls need one answering flow made by hand in Exotel.",
        } satisfies NumberAccount,
      ],
      [`${NUMBER_ACCOUNTS_PATH}/pipecat/held?tenant_id=${TENANT}`]: [],
    });
    await openDrawer();
    expect(await screen.findByText(/starts ringing when you switch/)).toBeTruthy();
    expect(screen.getByText("Incoming calls are not ready")).toBeTruthy();
    expect(await screen.findByText("Buy the number in the Exotel dashboard. It then shows here.")).toBeTruthy();
    expect(screen.queryByText("Buy a new one")).toBeNull();
  });

  it("says when a number is held where calls no longer run", async () => {
    await render(healthy([number({ provider: "plivo", held_by: "Our Plivo account", usable_now: false })]));
    expect(await screen.findByText("Held by Our Plivo account")).toBeTruthy();
    expect(screen.getByText(/Not usable for outgoing calls/)).toBeTruthy();
  });
});

describe("taking back a number of our own account", () => {
  it("keeps a number of our own account when it is taken back, and offers nothing on a released one", async () => {
    const kept: string[] = [];
    await render({
      ...healthy([
        number({ engine_owned: true }),
        number({
          id: "0192f0aa-7777-7000-8000-000000000444",
          e164: "+918041234568",
          engine_owned: true,
          released: true,
        }),
      ]),
      [`POST /v1/admin/numbers/tenants/${TENANT}/${NUMBER}/release?keep=true`]: () => {
        kept.push(NUMBER);
        return {};
      },
    });

    fireEvent.click(await screen.findByRole("button", { name: "More actions for +91 80412 34567" }));
    const menu = await screen.findByRole("menu");
    expect(within(menu).getByRole("menuitem", { name: "Give it up for good" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "More actions for +91 80412 34568" })).toBeNull();
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Take it back" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/stays ours, free to give again/)).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Take it back" }));
    await waitFor(() => expect(kept).toEqual([NUMBER]));
  });
});
