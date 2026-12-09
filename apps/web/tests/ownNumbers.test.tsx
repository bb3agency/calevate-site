import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { firstPeriodSentence } from "@/app/c/[slug]/phone-number/OwnNumbers";
import PhoneNumberPage from "@/app/c/[slug]/phone-number/page";
import VerifyBusinessPage from "@/app/c/[slug]/verify-business/page";
import type { Me } from "@/lib/api/client";
import { OWN_NUMBERS_PATHS, type OwnNumbersStatus } from "@/lib/api/ownNumbers";

import { expectNoA11yViolations } from "./a11y";
import { DLT_NOT_RECORDED, KYC_NOT_STARTED } from "./fixtures/sharedReads";
import {
  CALLING_NUMBERS_NOT_APPLICABLE,
  CALLING_NUMBERS_PATH,
  problem,
  renderClientPage,
  type ApiCall,
  type Routes,
} from "./harness";
import { NO_FORWARDING_ROUTES, PHONE_NUMBERS_SETTINGS_ROUTES } from "./fixtures/forwarding";

/**
 * A phone number in the business's own name (D-693), on the client's phone-number screen.
 *
 * - Each step the server names is drawn as that step, never as a button the purchase gate
 *   will refuse.
 * - A press of Buy is ONE request key, reused on "press Buy again", so a retry finishes the
 *   same purchase instead of renting a second number.
 * - The confirmation claims a charge only when `first_period` says one happened.
 * - Releasing warns that it is permanent and that this month is not refunded.
 * - White label: no screen here names the company that hosts the calls.
 */

const OWNER: Me = {
  impersonating: false,
  withheld_acts: [],
  permissions: ["calls:read", "leads:read", "org:read", "org:manage", "wallet:read"],
  realm: "client",
  role: "owner",
  user_id: "user_1",
  organization: null,
};

const NUMBER_ID = "0192f0aa-7777-7000-8000-000000000abc";

function status(over: Partial<OwnNumbersStatus> = {}): OwnNumbersStatus {
  return {
    available: true,
    paid: true,
    trial: null,
    step: "ready",
    blocker: null,
    account_setup: "active",
    kyc_status: "verified",
    business_status: "accepted",
    business_review_note: null,
    business_submitted_at: "2026-10-08T09:41:12Z",
    business_details_by: "client",
    can_send_business_details: false,
    inr_per_month: "499.00",
    ...over,
  };
}

function offer(n: number) {
  return { number: `91801234567${n}`, e164: `+91801234567${n}`, city: "Hyderabad", inr_per_month: "499.00" };
}

const FIRST_PAGE = `${OWN_NUMBERS_PATHS.available("Hyderabad", "", null)}`;
const SECOND_PAGE = `${OWN_NUMBERS_PATHS.available("Hyderabad", "", "c2")}`;

function routes(own: OwnNumbersStatus, extra: Routes = {}): Routes {
  return {
    "/v1/me": OWNER,
    ...NO_FORWARDING_ROUTES,
    ...PHONE_NUMBERS_SETTINGS_ROUTES,
    "/v1/campaigns/numbers": [],
    "/v1/agents": [{ id: "agent-1", name: "Reception", status: "live" }],
    [OWN_NUMBERS_PATHS.status]: own,
    [OWN_NUMBERS_PATHS.cities]: [
      { name: "Hyderabad", available: 12 },
      { name: "Bengaluru", available: 3 },
    ],
    [FIRST_PAGE]: { numbers: [offer(1), offer(2)], next_cursor: "c2" },
    [SECOND_PAGE]: { numbers: [offer(3)], next_cursor: null },
    ...extra,
  };
}

function bodies(calls: ApiCall[], path: string): Record<string, unknown>[] {
  return calls
    .filter((call) => call.method === "POST" && call.path === path)
    .map((call) => JSON.parse(call.body ?? "null") as Record<string, unknown>);
}

/** A control gated on the account's permissions, once `/v1/me` has answered. */
async function enabledButton(name: string | RegExp): Promise<HTMLButtonElement> {
  const button = (await screen.findByRole("button", { name })) as HTMLButtonElement;
  await waitFor(() => expect(button.disabled).toBe(false));
  return button;
}

async function search() {
  fireEvent.change(await screen.findByLabelText("City"), { target: { value: "Hyderabad" } });
  fireEvent.click(screen.getByRole("button", { name: "Show numbers" }));
  await enabledButton("Buy +91 80123 45671");
}

/** An unpaid account on a free trial: the server refuses numbers with the add-credit step. */
function onTrial(over: Partial<OwnNumbersStatus> = {}): OwnNumbersStatus {
  return status({
    paid: false,
    trial: "running",
    step: "add_credit",
    blocker: "trial_numbers_unavailable",
    account_setup: "not_provisioned",
    business_status: null,
    business_submitted_at: null,
    ...over,
  });
}

const CREDITS_HREF = "/c/acme/billing?tab=credits";

describe("one story about getting a number (e2e audit OB-6, OB-24)", () => {
  it("where we add the numbers ourselves, says so once with one way to ask", async () => {
    await renderClientPage(<PhoneNumberPage />, routes(status({ available: false, step: null })));
    expect(await screen.findByText("Get a number in your business's name")).toBeTruthy();
    expect(screen.getAllByRole("button", { name: "Ask for a number" })).toHaveLength(1);
    expect(screen.queryByText("No number yet.")).toBeNull();
    expect(document.body.textContent).not.toMatch(/arranged with us|We set it up with you|operator/i);
  });

  it("tells the owner what to do when callers see Suspected spam", async () => {
    await renderClientPage(<PhoneNumberPage />, routes(status()));
    fireEvent.click(await screen.findByText(/If callers see/));
    const register = await screen.findByRole("link", { name: /Register with Hiya/ });
    expect(register.getAttribute("href")).toMatch(/^https:\/\/business\.hiya\.com\//);
    expect(screen.getByText("Pause calls from that number until the label goes.")).toBeTruthy();
  });
});

describe("what the page shows for the account's state", () => {
  it("on a trial: says calls use the shared number, offers credit, and marks no step next", async () => {
    await renderClientPage(<PhoneNumberPage />, routes(onTrial()));
    expect(await screen.findByRole("heading", { name: "Your own phone number comes after the trial" })).toBeTruthy();
    expect(screen.getByText(/Trial calls use a shared number/)).toBeTruthy();
    const credit = screen.getAllByRole("link", { name: "Add credit" });
    expect(credit).toHaveLength(1);
    expect(credit[0].getAttribute("href")).toContain(CREDITS_HREF);
    // The verification already done shows as Done, so it does not read as lost.
    expect(screen.getByText("After you add credit")).toBeTruthy();
    expect(screen.getByText("Done")).toBeTruthy();
    expect(screen.queryByText("Next step")).toBeNull();
    expect(screen.queryByText("Waiting")).toBeNull();
    expect(screen.queryByText("Not sent yet.")).toBeNull();
    expect(screen.queryByRole("button", { name: /Send/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Show numbers" })).toBeNull();
    // The flow says the trial itself, so the generic trial notice is not repeated above it.
    expect(screen.queryByText("Add credit to go live")).toBeNull();
  });

  it("on a trial with the business unverified: offers no verification, which opens after credit", async () => {
    await renderClientPage(<PhoneNumberPage />, routes(onTrial({ kyc_status: "not_started" })));
    await screen.findByRole("heading", { name: "Your own phone number comes after the trial" });
    // The server refuses every verification write on a trial (`trial_kyc_unavailable`).
    expect(screen.queryByRole("link", { name: "Verify your business" })).toBeNull();
    expect(screen.queryByText(/already verified/)).toBeNull();
    expect(screen.getByText("Needs your certificate and the owner's ID.")).toBeTruthy();
    expect(screen.getAllByRole("link", { name: "Add credit" })).toHaveLength(1);
    expect(screen.queryByText("Next step")).toBeNull();
  });

  it("after a trial that ended unpaid: says credit comes first, with credit the one action", async () => {
    await renderClientPage(<PhoneNumberPage />, routes(onTrial({ trial: "ended" })));
    expect(await screen.findByRole("heading", { name: "Add credit to get your own phone number" })).toBeTruthy();
    expect(
      screen.getByText(
        "Your trial has ended. Add credit to get a number.",
      ),
    ).toBeTruthy();
    expect(screen.getAllByRole("link", { name: "Add credit" })[0].getAttribute("href")).toContain(CREDITS_HREF);
    expect(screen.queryByText("Next step")).toBeNull();
    expect(screen.queryByRole("button", { name: /Send/ })).toBeNull();
  });

  it("with no trial and nothing paid: asks for credit, since the calling account comes with it", async () => {
    await renderClientPage(
      <PhoneNumberPage />,
      routes(
        status({
          paid: false,
          trial: null,
          step: "workspace",
          blocker: "engine_workspace_not_provisioned",
          account_setup: "not_provisioned",
          business_status: null,
        }),
      ),
    );
    expect(await screen.findByRole("heading", { name: "Add credit to get your own phone number" })).toBeTruthy();
    expect(screen.getByText("Add credit to get your own number.")).toBeTruthy();
    expect(screen.queryByText("Your calling account is being set up")).toBeNull();
    expect(screen.queryByText(/trial/)).toBeNull();
  });

  it("once paid: shows the three steps with the server's step marked next", async () => {
    await renderClientPage(
      <PhoneNumberPage />,
      routes(status({ step: "business_details", business_status: null, can_send_business_details: true })),
    );
    const next = await screen.findByText("Next step");
    expect(next.closest("li")?.textContent).toContain("Business details for phone numbers");
    expect(screen.getAllByText("Next step")).toHaveLength(1);
    expect(screen.queryByRole("link", { name: "Add credit" })).toBeNull();
  });

  it("has no violations on a trial", async () => {
    const { container } = await renderClientPage(<PhoneNumberPage />, routes(onTrial()));
    await screen.findByRole("heading", { name: "Your own phone number comes after the trial" });
    await expectNoA11yViolations(container, "phone-number: on a trial");
  });
});

describe("the three steps, as the server names them", () => {
  it("says the calling account is being set up, and asks nothing of the client", async () => {
    await renderClientPage(
      <PhoneNumberPage />,
      routes(status({ step: "workspace", account_setup: "pending", business_status: null })),
    );
    expect(await screen.findByText("Your calling account is being set up")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Send business details/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Show numbers" })).toBeNull();
    // A verified business with the account still being set up has nothing to do next: the
    // details cannot be sent until the calling account exists.
    expect(screen.queryByText("Next step")).toBeNull();
  });

  it("sends an unverified business to verify first, with the later steps waiting", async () => {
    await renderClientPage(
      <PhoneNumberPage />,
      routes(status({ step: "verify_business", kyc_status: "not_started", business_status: null })),
    );
    const link = await screen.findByRole("link", { name: "Verify your business" });
    expect(link.getAttribute("href")).toContain("/c/acme/verify-business");
    expect(screen.getAllByText("Waiting")).toHaveLength(2);
    expect(screen.queryByRole("button", { name: /Send/ })).toBeNull();
  });

  it("asks nothing of the owner while the documents are with the review team", async () => {
    await renderClientPage(
      <PhoneNumberPage />,
      routes(status({ step: "verify_business", kyc_status: "in_review", business_status: null })),
    );
    expect(await screen.findByText("Your documents are with our review team.")).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Verify your business" })).toBeNull();
    expect(screen.queryByText("Next step")).toBeNull();
  });

  it("sends the business details when nothing has been sent yet", async () => {
    const { calls } = await renderClientPage(
      <PhoneNumberPage />,
      routes(status({ step: "business_details", business_status: null, can_send_business_details: true }), {
        [`POST ${OWN_NUMBERS_PATHS.businessDetails}`]: {
          business_status: "submitted",
          business_review_note: null,
        },
      }),
    );
    expect(await screen.findByText("Not sent yet.")).toBeTruthy();
    fireEvent.click(await enabledButton("Send business details"));
    await waitFor(() =>
      expect(calls.filter((call) => call.method === "POST" && call.path === OWN_NUMBERS_PATHS.businessDetails))
        .toHaveLength(1),
    );
  });

  it("where our team sends the details, waits on us and offers no send", async () => {
    await renderClientPage(
      <PhoneNumberPage />,
      routes(status({ step: "business_details", business_status: "none", business_details_by: "our_team" })),
    );
    expect(await screen.findByText(/Our team sends them for approval/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Send/ })).toBeNull();
    expect(screen.queryByText("Not sent yet.")).toBeNull();
  });

  it("where our team sends the details, says a review takes about a day", async () => {
    await renderClientPage(
      <PhoneNumberPage />,
      routes(status({ step: "business_details", business_status: "submitted", business_details_by: "our_team" })),
    );
    expect(await screen.findByText("Being checked. Usually within a day.")).toBeTruthy();
  });

  it("asks a business with no GST registration to contact us", async () => {
    await renderClientPage(
      <PhoneNumberPage />,
      routes(status({ step: "business_details", business_status: "needs_gst", business_details_by: "our_team" })),
    );
    expect(await screen.findByText(/Needs your GST registration/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Contact us" }).getAttribute("href")).toMatch(/^mailto:/);
  });

  it("offers the buy flow where our team sent the details and they are approved", async () => {
    await renderClientPage(<PhoneNumberPage />, routes(status({ business_details_by: "our_team" })));
    await search();
    expect(screen.getByRole("button", { name: "Buy +91 80123 45671" })).toBeTruthy();
  });

  it("says the details are being checked", async () => {
    await renderClientPage(
      <PhoneNumberPage />,
      routes(status({ step: "business_details", business_status: "submitted" })),
    );
    expect(await screen.findByText(/Being checked/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Send/ })).toBeNull();
  });

  it("shows a rejection's review note and offers to fix and send again", async () => {
    await renderClientPage(
      <PhoneNumberPage />,
      routes(
        status({
          step: "business_details",
          business_status: "rejected",
          business_review_note: "The name on the certificate does not match.",
          can_send_business_details: true,
        }),
      ),
    );
    expect(await screen.findByText("The name on the certificate does not match.")).toBeTruthy();
    // The details sent are the verified ones, which the owner can no longer edit.
    expect(screen.getByRole("link", { name: "Ask us to correct them" }).getAttribute("href")).toMatch(/^mailto:/);
    expect(screen.queryByRole("link", { name: "Verify your business" })).toBeNull();
    expect((await enabledButton("Send the details again")).disabled).toBe(false);
  });

  it("offers no send while the server says the details may not be sent", async () => {
    await renderClientPage(
      <PhoneNumberPage />,
      routes(status({ step: "business_details", business_status: "rejected", can_send_business_details: false })),
    );
    expect(await screen.findByText("Not approved.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Send/ })).toBeNull();
  });

  it("words an expired approval and offers to send again", async () => {
    await renderClientPage(
      <PhoneNumberPage />,
      routes(status({ step: "business_details", business_status: "expired", can_send_business_details: true })),
    );
    expect(await screen.findByText("Approval lapsed. Send the details again.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Send the details again" })).toBeTruthy();
  });

  it("sends a suspended approval to us, never to a resend the server refuses", async () => {
    await renderClientPage(
      <PhoneNumberPage />,
      routes(
        status({
          step: "business_details",
          business_status: "suspended",
          business_review_note: "Approval withdrawn by the authority.",
          can_send_business_details: false,
        }),
      ),
    );
    expect(await screen.findByText("Approval withdrawn. Please contact us.")).toBeTruthy();
    expect(screen.getByText("Approval withdrawn by the authority.")).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Ask us to correct them" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Send/ })).toBeNull();
    // "Please contact us" is a button, not a sentence with nowhere to go (Y5-05).
    expect(screen.getByRole("link", { name: "Contact us" }).getAttribute("href")).toMatch(/^mailto:/);
  });

  it("says numbers are not on sale yet while no price is set", async () => {
    await renderClientPage(<PhoneNumberPage />, routes(status({ step: "price", inr_per_month: null })));
    expect(await screen.findByText("Not on sale yet. We will tell you.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Show numbers" })).toBeNull();
  });
});

describe("buying a number", () => {
  it("pages through the numbers with the cursor and shows our monthly price", async () => {
    const { calls } = await renderClientPage(<PhoneNumberPage />, routes(status()));
    await search();
    expect(screen.getAllByText(/₹499(\.00)? a month/).length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "Load more" }));
    expect(await screen.findByRole("button", { name: "Buy +91 80123 45673" })).toBeTruthy();
    expect(calls.some((call) => call.path === SECOND_PAGE)).toBe(true);
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("searches again when the same search is pressed after it failed", async () => {
    let failing = true;
    const { calls } = await renderClientPage(
      <PhoneNumberPage />,
      routes(status(), {
        [FIRST_PAGE]: () =>
          failing
            ? problem(503, { type: "about:blank", title: "Unavailable", status: 503, detail: "Search failed." })
            : { numbers: [offer(1)], next_cursor: null },
      }),
    );
    fireEvent.change(await screen.findByLabelText("City"), { target: { value: "Hyderabad" } });
    fireEvent.click(screen.getByRole("button", { name: "Show numbers" }));
    await screen.findByText("Search failed.");
    failing = false;
    await waitFor(() =>
      expect((screen.getByRole("button", { name: "Show numbers" }) as HTMLButtonElement).disabled).toBe(false),
    );
    fireEvent.click(screen.getByRole("button", { name: "Show numbers" }));
    await enabledButton("Buy +91 80123 45671");
    expect(calls.filter((call) => call.path === FIRST_PAGE)).toHaveLength(2);
  });

  it("reuses one request key when Buy is pressed again after an unconfirmed purchase", async () => {
    let attempt = 0;
    const { calls } = await renderClientPage(
      <PhoneNumberPage />,
      routes(status(), {
        [`POST ${OWN_NUMBERS_PATHS.purchase}`]: () => {
          attempt += 1;
          return attempt === 1
            ? problem(409, {
                type: "https://calevate.tech/problems/engine_number_purchase_unconfirmed",
                detail: "The purchase could not be confirmed.",
              })
            : {
                number_id: NUMBER_ID,
                e164: "+918012345671",
                inr_per_month: "499.00",
                attachment: "applied",
                replayed: false,
                first_period: "charged",
              };
        },
      }),
    );
    await search();
    fireEvent.click(screen.getByRole("button", { name: "Buy +91 80123 45671" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/₹499(\.00)? a month while you keep it/)).toBeTruthy();
    fireEvent.change(within(dialog).getByLabelText(/^Agent \(optional\)/), {
      target: { value: "agent-1" },
    });
    expect(within(dialog).getByText("Calls to it reach Reception.")).toBeTruthy();

    fireEvent.click(within(dialog).getByRole("button", { name: "Buy this number" }));
    expect(await within(dialog).findByText(/Press Buy again/)).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Buy this number" }));

    expect(
      await screen.findByText(/₹499(\.00)? charged now, then monthly\./),
    ).toBeTruthy();
    const sent = bodies(calls, OWN_NUMBERS_PATHS.purchase);
    expect(sent).toHaveLength(2);
    expect(sent[0]).toEqual({
      number: "918012345671",
      agent_id: "agent-1",
      direction: "both",
      request_key: sent[0].request_key,
      inr_per_month: "499.00",
    });
    expect(sent[0].request_key).toMatch(/^[A-Za-z0-9_-]{8,100}$/);
    expect(sent[1].request_key).toBe(sent[0].request_key);
    // Buying takes the emailed code for this account, as Pip's purchase does (D-893).
    const confirms = calls
      .filter((call) => call.path === OWN_NUMBERS_PATHS.purchase)
      .map((call) => call.headers["X-Confirm-Action"]);
    expect(confirms).toHaveLength(2);
    for (const confirm of confirms) expect(confirm).toMatch(/^buy_number:[a-z0-9-]+$/);
  });

  it("mints a fresh key for a fresh press of Buy", async () => {
    const { calls } = await renderClientPage(
      <PhoneNumberPage />,
      routes(status(), {
        [`POST ${OWN_NUMBERS_PATHS.purchase}`]: problem(409, {
          type: "https://calevate.tech/problems/engine_number_unavailable",
          detail: "Taken.",
        }),
      }),
    );
    await search();
    fireEvent.click(screen.getByRole("button", { name: "Buy +91 80123 45671" }));
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Buy this number" }));
    // The server sends this code for any refusal of the number, so the copy names both causes.
    expect(await screen.findByText(/Taken, or your details are in review/)).toBeTruthy();
    expect(screen.getByText(/Nothing charged/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    fireEvent.click(screen.getByRole("button", { name: "Buy +91 80123 45672" }));
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Buy this number" }));
    await waitFor(() => expect(bodies(calls, OWN_NUMBERS_PATHS.purchase)).toHaveLength(2));
    const [first, second] = bodies(calls, OWN_NUMBERS_PATHS.purchase);
    expect(second.request_key).not.toBe(first.request_key);
  });

  it("sends a changed price back to the list instead of refusing Buy again", async () => {
    const { calls } = await renderClientPage(
      <PhoneNumberPage />,
      routes(status(), {
        [`POST ${OWN_NUMBERS_PATHS.purchase}`]: problem(409, {
          type: "https://calevate.tech/problems/number_price_changed",
          detail: "The price changed.",
        }),
      }),
    );
    await search();
    const searches = () => calls.filter((call) => call.method === "GET" && call.path.includes("available")).length;
    const before = searches();
    fireEvent.click(screen.getByRole("button", { name: "Buy +91 80123 45671" }));
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Buy this number" }));
    expect(await screen.findByText("The price has changed. Nothing was charged.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "See the new price" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(searches()).toBeGreaterThan(before));
  });

  it("offers a top-up when the credit cannot cover the first month", async () => {
    await renderClientPage(
      <PhoneNumberPage />,
      routes(status(), {
        [`POST ${OWN_NUMBERS_PATHS.purchase}`]: problem(402, {
          type: "https://calevate.tech/problems/number_insufficient_credit",
          detail: "Not enough credit.",
        }),
      }),
    );
    await search();
    fireEvent.click(screen.getByRole("button", { name: "Buy +91 80123 45671" }));
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Buy this number" }));
    expect(await screen.findByText(/Not enough credit for the first month/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Top up credit" })).toBeTruthy();
  });

  async function buyAnswering(answer: Record<string, unknown>, extra: Record<string, unknown> = {}) {
    await renderClientPage(
      <PhoneNumberPage />,
      routes(status(), {
        ...extra,
        [`POST ${OWN_NUMBERS_PATHS.purchase}`]: {
          number_id: NUMBER_ID,
          e164: "+918012345671",
          inr_per_month: "499.00",
          ...answer,
        },
      }),
    );
    await search();
    fireEvent.click(screen.getByRole("button", { name: "Buy +91 80123 45671" }));
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Buy this number" }));
    await screen.findByText("+91 80123 45671 is yours");
  }

  it("asks for a line when no line answers the new number", async () => {
    await buyAnswering({ attachment: "unchanged", replayed: false, first_period: "charged", inbound_line_id: null });
    expect(screen.getByText("No inbound line answers it yet, so callers hear nothing.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Make a line" }).getAttribute("href")).toBe("/c/acme/inbound");
  });

  it("says the draft line the new number went to answers nobody until it is live", async () => {
    await buyAnswering(
      { attachment: "unchanged", replayed: false, first_period: "charged", inbound_line_id: "l1" },
      {
        "/v1/inbound-lines/l1": {
          id: "l1",
          name: "Calls to your number",
          agent_id: "a1",
          agent_name: "Anjali",
          main_task: "Answer callers.",
          script: { opening_line: "Hello" },
          proposal: null,
          version: 1,
          published_at: null,
          live: false,
          actions_off: [],
          source_ids: [],
          numbers: [{ id: NUMBER_ID, e164: "+918012345671" }],
          created_at: "2026-11-16T04:00:00Z",
        },
      },
    );
    expect(await screen.findByText(/is a draft\. Callers hear nothing until it is live\./)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Put it live" })).toBeTruthy();
  });

  it("says an earlier request already bought it, and claims no charge, on a replay", async () => {
    await buyAnswering({ attachment: "unchanged", replayed: true, first_period: "replayed" });
    expect(screen.getByText("Your earlier try already bought this number.")).toBeTruthy();
    expect(screen.queryByText(/charged now/)).toBeNull();
  });

  it("says the agent must be published again when the number cannot reach it", async () => {
    await buyAnswering({ attachment: "other_workspace", replayed: false, first_period: "charged" });
    expect(screen.getByText("Publish the agent again, then pick it below.")).toBeTruthy();
  });

  it("keeps only digits in the search, ten at most, so the server never refuses it", async () => {
    const searched = OWN_NUMBERS_PATHS.available("Hyderabad", "9180123456", null);
    const { calls } = await renderClientPage(
      <PhoneNumberPage />,
      routes(status(), { [searched]: { numbers: [], next_cursor: null } }),
    );
    fireEvent.change(await screen.findByLabelText("City"), { target: { value: "Hyderabad" } });
    const digits = screen.getByLabelText("Digits it contains (optional)") as HTMLInputElement;
    fireEvent.change(digits, { target: { value: "+91 80-1234 5678 99" } });
    expect(digits.value).toBe("9180123456");
    expect(digits.maxLength).toBe(10);
    expect(digits.inputMode).toBe("numeric");
    fireEvent.click(screen.getByRole("button", { name: "Show numbers" }));
    await waitFor(() =>
      expect(calls.some((call) => call.path === searched)).toBe(true),
    );
  });

  it("takes the digits a Telugu keyboard types, and says the digits found nothing rather than the city", async () => {
    const searched = OWN_NUMBERS_PATHS.available("Hyderabad", "4321", null);
    const { calls } = await renderClientPage(
      <PhoneNumberPage />,
      routes(status(), { [searched]: { numbers: [], next_cursor: null } }),
    );
    fireEvent.change(await screen.findByLabelText("City"), { target: { value: "Hyderabad" } });
    const digits = screen.getByLabelText("Digits it contains (optional)") as HTMLInputElement;
    // U+0C66 is Telugu zero; "౪౩౨౧" is 4321.
    const telugu = [4, 3, 2, 1].map((d) => String.fromCodePoint(0x0c66 + d)).join("");
    fireEvent.change(digits, { target: { value: telugu } });
    expect(digits.value).toBe("4321");
    fireEvent.click(screen.getByRole("button", { name: "Show numbers" }));
    await waitFor(() => expect(calls.some((call) => call.path === searched)).toBe(true));
    // The city may have free numbers; none of them holds these digits.
    expect(await screen.findByText(/No free number in Hyderabad has 4321 in it/)).toBeTruthy();
    expect(screen.queryByText(/No number is free in Hyderabad/)).toBeNull();
  });
});

describe("what the confirmation says was charged", () => {
  it.each([
    ["charged", /^₹499(\.00)? charged now, then monthly\.$/],
    ["invoiced", /^₹499(\.00)? a month\. First month on your next invoice\.$/],
    ["trial", /^₹499(\.00)? a month\. Free until your trial ends\.$/],
    ["closed", /^₹499(\.00)? a month\.$/],
    ["before_first_period", /^₹499(\.00)? a month\.$/],
    [null, /^₹499(\.00)? a month\.$/],
  ] as const)("words %s", (period, wording) => {
    expect(firstPeriodSentence(period, "499.00")).toMatch(wording);
  });

  it("claims no charge for a replayed purchase", () => {
    const sentence = firstPeriodSentence("replayed", "499.00");
    expect(sentence).not.toMatch(/charged/);
    expect(sentence).toBe("Your earlier try already bought this number.");
  });
});

describe("releasing a number", () => {
  const held = [
    {
      id: NUMBER_ID,
      e164: "+918012345671",
      series: "standard",
      dlt_status: "pending",
      supplied_by_us: true,
      answerable: true,
      agent_id: null,
      direction: "both",
      releasable: true,
    },
  ];

  it("offers no Release on a number the server will not let this account release", async () => {
    await renderClientPage(
      <PhoneNumberPage />,
      routes(status(), {
        "/v1/campaigns/numbers": [{ ...held[0], releasable: false }],
      }),
    );
    expect(await screen.findByText("+91 80123 45671")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Release this number" })).toBeNull();
  });

  it("warns that it is permanent and this month is not refunded, then releases", async () => {
    const { calls } = await renderClientPage(
      <PhoneNumberPage />,
      routes(status(), {
        "/v1/campaigns/numbers": held,
        [`POST ${OWN_NUMBERS_PATHS.release(NUMBER_ID)}`]: { number_id: NUMBER_ID, released: true },
      }),
    );
    fireEvent.click(await enabledButton("Release this number"));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/Permanent. It stops ringing now./)).toBeTruthy();
    expect(within(dialog).getByText(/Anyone may take it next/)).toBeTruthy();
    expect(within(dialog).getByText(/No refund for this month\. The monthly charge stops\./)).toBeTruthy();
    expect(bodies(calls, OWN_NUMBERS_PATHS.release(NUMBER_ID))).toHaveLength(0);

    fireEvent.click(within(dialog).getByRole("button", { name: "Release it for good" }));
    expect(await screen.findByText(/is released\. Its monthly charge has stopped\./)).toBeTruthy();
    expect(bodies(calls, OWN_NUMBERS_PATHS.release(NUMBER_ID))).toEqual([{ confirm: true }]);
  });
});

describe("a number that can no longer call out", () => {
  it.each([
    ["both", "Reception answers calls to this number."],
    ["outbound", "Reception can no longer call out from this number."],
  ])("never says its %s agent calls out from it", async (direction, words) => {
    await renderClientPage(
      <PhoneNumberPage />,
      routes(status({ available: false }), {
        "/v1/agents": [{ id: "agent-1", name: "Reception", status: "live", direction }],
        "/v1/campaigns/numbers": [
          {
            id: NUMBER_ID,
            e164: "+918012345671",
            series: "standard",
            dlt_status: "pending",
            supplied_by_us: true,
            answerable: false,
            places_calls: false,
            agent_id: "agent-1",
            direction: "both",
            releasable: false,
            held: false,
            release_at: null,
          },
        ],
      }),
    );
    expect(await screen.findByText(words)).toBeTruthy();
    expect(document.body.textContent).not.toContain("calls out from it");
  });
});

describe("a held number (D-860)", () => {
  const heldNumber = {
    id: NUMBER_ID,
    e164: "+918012345671",
    series: "standard",
    dlt_status: "pending",
    supplied_by_us: true,
    answerable: false,
    agent_id: "agent-1",
    direction: "both",
    releasable: true,
    held: true,
    // 18:30 UTC on the 6th is the start of the 7th in India.
    release_at: "2026-11-06T18:30:00Z",
  };

  it("says calls stopped and the IST day it is released, with credit the one action", async () => {
    const { container } = await renderClientPage(
      <PhoneNumberPage />,
      routes(status(), { "/v1/campaigns/numbers": [heldNumber] }),
    );
    expect(await screen.findByText("Calls stopped. Add credit to keep this number.")).toBeTruthy();
    expect(screen.getByText("Released on Saturday, 7 November.")).toBeTruthy();
    expect(screen.getByText("Calls stopped")).toBeTruthy();
    const topUp = screen.getAllByRole("link", { name: "Add credit" });
    expect(topUp.some((link) => link.getAttribute("href") === CREDITS_HREF)).toBe(true);
    // Not the "still connecting it" sentence: nothing is being connected.
    expect(screen.queryByText(/we are still\s+connecting it/)).toBeNull();
    await expectNoA11yViolations(container, "phone-number: a held number");
  });

  it("says so without a date while the date is still being worked out", async () => {
    await renderClientPage(
      <PhoneNumberPage />,
      routes(status(), { "/v1/campaigns/numbers": [{ ...heldNumber, release_at: null }] }),
    );
    expect(await screen.findByText("Calls stopped. Add credit to keep this number.")).toBeTruthy();
    expect(screen.getByText("Released soon.")).toBeTruthy();
  });
});

describe("a number on an Inbound line (D-1008)", () => {
  const free = {
    id: NUMBER_ID,
    e164: "+918012345671",
    series: "standard",
    dlt_status: "pending",
    supplied_by_us: true,
    answerable: true,
    agent_id: null,
    direction: "both",
    releasable: false,
  };

  it("offers the line instead of an agent picker", async () => {
    await renderClientPage(
      <PhoneNumberPage />,
      routes(status(), {
        "/v1/campaigns/numbers": [
          { ...free, agent_id: "agent-1", inbound_line_id: "line-1", inbound_line_name: "Front desk" },
        ],
      }),
    );
    expect(await screen.findByText("Answers with your Inbound line “Front desk”.")).toBeTruthy();
    const change = screen.getByRole("link", { name: "Change in Inbound" });
    expect(change.getAttribute("href")).toBe("/c/acme/inbound/line-1");
    expect(screen.queryByLabelText("Agent")).toBeNull();
    // The line decides who answers, so the card does not also say the agent does.
    expect(screen.queryByText(/Reception answers calls/)).toBeNull();
  });

  it("names no line it cannot name", async () => {
    await renderClientPage(
      <PhoneNumberPage />,
      routes(status(), {
        "/v1/campaigns/numbers": [{ ...free, inbound_line_id: "line-1", inbound_line_name: null }],
      }),
    );
    expect(await screen.findByText("Answers with one of your Inbound lines.")).toBeTruthy();
  });

  it("sends a refused change to Inbound, for a number put on a line since the page loaded", async () => {
    const { calls } = await renderClientPage(
      <PhoneNumberPage />,
      routes(status(), {
        "/v1/campaigns/numbers": [free],
        [`POST /v1/numbers/${NUMBER_ID}/assign`]: problem(422, {
          type: "https://calevate.tech/problems/number_on_inbound_line",
          title: "We cannot do that",
          detail: "This number answers with your Inbound line “Front desk”.",
          remediation: "To change who answers it, change it in Inbound, on that line.",
        }),
      }),
    );
    fireEvent.change(await screen.findByLabelText("Agent"), { target: { value: "agent-1" } });
    fireEvent.click(await enabledButton("Save"));
    expect(await screen.findByText(/answers with your Inbound line “Front desk”/)).toBeTruthy();
    const open = await screen.findByRole("link", { name: "Open Inbound" });
    expect(open.getAttribute("href")).toBe("/c/acme/inbound");
    // The list is read again, so the card shows the line the number is on now.
    await waitFor(() =>
      expect(calls.filter((call) => call.path === "/v1/campaigns/numbers").length).toBeGreaterThan(1),
    );
  });
});

describe("a number the voice platform did not connect", () => {
  it("is saved to the agent, so the same choice can be saved again", async () => {
    const number = {
      id: NUMBER_ID,
      e164: "+918012345671",
      series: "standard",
      dlt_status: "pending",
      supplied_by_us: true,
      answerable: false,
      agent_id: null as string | null,
      direction: "both",
      releasable: false,
    };
    let failed = 1;
    const { calls } = await renderClientPage(
      <PhoneNumberPage />,
      routes(status(), {
        "/v1/campaigns/numbers": () => [number],
        [`POST /v1/numbers/${NUMBER_ID}/assign`]: () => {
          number.agent_id = "agent-1";
          return { number_id: NUMBER_ID, agent_id: "agent-1", bound: 1 - failed, released: 0, failed, unsupported: 0 };
        },
      }),
    );
    fireEvent.change(await screen.findByLabelText("Agent"), { target: { value: "agent-1" } });
    fireEvent.click(await enabledButton("Save"));
    expect(await screen.findByText("Could not connect it to that agent. Try again.")).toBeTruthy();
    await waitFor(() =>
      expect(calls.filter((call) => call.path === "/v1/campaigns/numbers").length).toBeGreaterThan(1),
    );

    failed = 0;
    fireEvent.click(await enabledButton("Save"));
    await waitFor(() => expect(screen.queryByText("Could not connect it to that agent. Try again.")).toBeNull());
    expect(bodies(calls, `/v1/numbers/${NUMBER_ID}/assign`)).toHaveLength(2);
  });
});

describe("a number whose agents did not load (§52)", () => {
  it("never says a number on an agent has no agent", async () => {
    await renderClientPage(
      <PhoneNumberPage />,
      routes(status(), {
        "/v1/campaigns/numbers": [
          {
            id: NUMBER_ID,
            e164: "+918012345671",
            series: "standard",
            dlt_status: "registered",
            supplied_by_us: true,
            answerable: true,
            agent_id: "agent-1",
            direction: "both",
            releasable: false,
          },
        ],
        "/v1/agents": problem(500, { title: "Server error" }),
      }),
    );
    expect(await screen.findByText("Server error")).toBeTruthy();
    expect(screen.queryByText("No agent yet")).toBeNull();
    expect(screen.queryByText("Pick an agent to use this number.")).toBeNull();
  });
});

describe("white label", () => {
  it("names no vendor anywhere on the journey, the search or the confirmation", async () => {
    const { container } = await renderClientPage(
      <PhoneNumberPage />,
      routes(
        status({
          step: "ready",
          business_status: "accepted",
        }),
      ),
    );
    await search();
    fireEvent.click(screen.getByRole("button", { name: "Buy +91 80123 45671" }));
    await screen.findByRole("dialog");
    expect(document.body.textContent ?? "").not.toMatch(/thinnest/i);
    expect(container.textContent ?? "").toMatch(/calling account|phone number/i);
  });

  it("names no vendor in any refusal or step state", async () => {
    for (const own of [
      status({ step: "workspace", account_setup: "plan_limit" }),
      status({ step: "business_details", business_status: "rejected", business_review_note: "Fix it." }),
      status({ step: "price", inr_per_month: null }),
    ]) {
      const { unmount } = await renderClientPage(<PhoneNumberPage />, routes(own));
      await screen.findByText("Get a phone number in your business's name");
      expect(document.body.textContent ?? "").not.toMatch(/thinnest/i);
      unmount();
    }
  });
});

describe("accessibility", () => {
  it("has no violations with the journey ready and numbers listed", async () => {
    const { container } = await renderClientPage(<PhoneNumberPage />, routes(status()));
    await search();
    await expectNoA11yViolations(container, "phone-number: own numbers journey");
  });

  it("has no violations with a rejected application", async () => {
    const { container } = await renderClientPage(
      <PhoneNumberPage />,
      routes(
        status({
          step: "business_details",
          business_status: "rejected",
          business_review_note: "The name does not match.",
          can_send_business_details: true,
        }),
      ),
    );
    await screen.findByText("The name does not match.");
    await expectNoA11yViolations(container, "phone-number: business details rejected");
  });
});

describe("the step card on Verify your business", () => {
  it("leads to phone numbers once the business is verified", async () => {
    await renderClientPage(<VerifyBusinessPage />, {
      "/v1/me": OWNER,
      ...NO_FORWARDING_ROUTES,
      "/v1/compliance/kyc": KYC_NOT_STARTED,
      "/v1/compliance/dlt-registration": DLT_NOT_RECORDED,
      "/v1/compliance/outbound-pledge": {
        version: 1,
        pledge_text: "We do not cold-call.",
        text_sha256: "0".repeat(64),
        is_current: true,
        accepted_version: 1,
        accepted_at: "2026-10-01T00:00:00Z",
      },
      [OWN_NUMBERS_PATHS.status]: status({ step: "business_details", business_status: "submitted" }),
    });
    expect(await screen.findByText("Phone numbers in your business's name")).toBeTruthy();
    expect(screen.getByText("Next: approval of your business details.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Go to phone numbers" }).getAttribute("href")).toContain(
      "/c/acme/phone-number",
    );
    expect(document.body.textContent ?? "").not.toMatch(/thinnest/i);
  });

  it("says the number comes after credit on a trial", async () => {
    await renderClientPage(<VerifyBusinessPage />, {
      "/v1/me": OWNER,
      ...NO_FORWARDING_ROUTES,
      "/v1/compliance/kyc": KYC_NOT_STARTED,
      "/v1/compliance/dlt-registration": DLT_NOT_RECORDED,
      "/v1/compliance/outbound-pledge": {
        version: 1,
        pledge_text: "We do not cold-call.",
        text_sha256: "0".repeat(64),
        is_current: true,
        accepted_version: 1,
        accepted_at: "2026-10-01T00:00:00Z",
      },
      [OWN_NUMBERS_PATHS.status]: onTrial(),
    });
    expect(await screen.findByText("Add credit first to get your own number.")).toBeTruthy();
  });
});

describe("calling numbers confirmed where the number is got (D-1116)", () => {
  const confirmedSoFar = {
    ...CALLING_NUMBERS_NOT_APPLICABLE,
    recorded: true,
    state: "notified",
    notified_on: "2026-11-20",
    declared_clis: ["+919848022338"],
    attested: true,
    attested_version: 2,
    effective: true,
    applies: true,
    confirmed_clis: ["+919848022338"],
  };
  const statement = CALLING_NUMBERS_NOT_APPLICABLE.attestation_text;
  const bought = (confirmed: boolean) => ({
    number_id: NUMBER_ID,
    e164: "+918012345671",
    inr_per_month: "499.00",
    attachment: "not_applicable",
    replayed: false,
    first_period: "charged",
    calling_number_confirmed: confirmed,
  });

  it("buys with the statement ticked, over the confirmed numbers plus the new one", async () => {
    const { calls } = await renderClientPage(
      <PhoneNumberPage />,
      routes(status(), {
        [CALLING_NUMBERS_PATH]: confirmedSoFar,
        [`POST ${OWN_NUMBERS_PATHS.purchase}`]: bought(true),
      }),
    );
    await search();
    fireEvent.click(screen.getByRole("button", { name: "Buy +91 80123 45671" }));
    const dialog = await screen.findByRole("dialog");
    const tick = (await within(dialog).findByRole("checkbox", { name: statement })) as HTMLInputElement;
    // The authorisation is pressed, never assumed.
    expect(tick.checked).toBe(false);
    expect(within(dialog).getByText(/Numbers listed: \+91 98480 22338, \+91 80123 45671/)).toBeTruthy();
    fireEvent.click(tick);
    fireEvent.click(within(dialog).getByRole("button", { name: "Buy this number" }));
    expect(await screen.findByText("Confirmed as a calling number.")).toBeTruthy();
    const [sent] = bodies(calls, OWN_NUMBERS_PATHS.purchase);
    expect(sent.calling_numbers).toEqual({
      declared_clis: ["+919848022338", "+918012345671"],
      attestation_version: CALLING_NUMBERS_NOT_APPLICABLE.attestation_version,
      attestation_sha256: CALLING_NUMBERS_NOT_APPLICABLE.attestation_sha256,
    });
  });

  it("buys without a confirmation when the statement is left unticked", async () => {
    const { calls } = await renderClientPage(
      <PhoneNumberPage />,
      routes(status(), {
        [CALLING_NUMBERS_PATH]: confirmedSoFar,
        [`POST ${OWN_NUMBERS_PATHS.purchase}`]: bought(false),
      }),
    );
    await search();
    fireEvent.click(screen.getByRole("button", { name: "Buy +91 80123 45671" }));
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Buy this number" }));
    await waitFor(() => expect(bodies(calls, OWN_NUMBERS_PATHS.purchase)).toHaveLength(1));
    expect(bodies(calls, OWN_NUMBERS_PATHS.purchase)[0]).not.toHaveProperty("calling_numbers");
  });

  it("offers a number our team recorded a one-tick confirm on the calling-numbers route", async () => {
    const recorded = {
      id: NUMBER_ID,
      e164: "+918012345671",
      series: "standard",
      dlt_status: "registered",
      supplied_by_us: true,
      answerable: true,
      agent_id: null,
      direction: "both",
      releasable: false,
    };
    const { calls } = await renderClientPage(
      <PhoneNumberPage />,
      routes(status(), {
        "/v1/campaigns/numbers": [recorded],
        [CALLING_NUMBERS_PATH]: { ...confirmedSoFar, unconfirmed_rented: ["+918012345671"] },
        [`POST ${CALLING_NUMBERS_PATH}`]: {
          ...confirmedSoFar,
          confirmed_clis: ["+919848022338", "+918012345671"],
        },
      }),
    );
    expect(await screen.findByText("Not confirmed as a calling number")).toBeTruthy();
    const confirm = (await screen.findByRole("button", { name: "Confirm this number" })) as HTMLButtonElement;
    fireEvent.click(screen.getByRole("checkbox", { name: statement }));
    await waitFor(() => expect(confirm.disabled).toBe(false));
    fireEvent.click(confirm);
    await waitFor(() => expect(bodies(calls, CALLING_NUMBERS_PATH)).toHaveLength(1));
    expect(bodies(calls, CALLING_NUMBERS_PATH)[0]).toEqual({
      declared_clis: ["+919848022338", "+918012345671"],
      attestation_version: CALLING_NUMBERS_NOT_APPLICABLE.attestation_version,
      attestation_sha256: CALLING_NUMBERS_NOT_APPLICABLE.attestation_sha256,
      withdraw: false,
    });
  });
});
