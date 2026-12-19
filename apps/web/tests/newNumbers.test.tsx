import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import NewNumbersPage from "@/app/admin/new-numbers/page";
import PhoneNumberPage from "@/app/c/[slug]/phone-number/page";
import type { Me } from "@/lib/api/client";
import {
  NEW_NUMBERS_PATH,
  NEW_NUMBER_PATH,
  sendPapersConfirmation,
  type NewNumber,
} from "@/lib/api/newNumbers";

import { expectNoA11yViolations } from "./a11y";
import { NO_FORWARDING_ROUTES, PHONE_NUMBERS_SETTINGS_ROUTES, WITH_LINE } from "./fixtures/forwarding";
import { JOURNEYS, REJECTED, detailOf, journey, newNumber } from "./fixtures/newNumbers";
import { problem, renderAdminPage, renderClientPage, type Routes } from "./harness";

/**
 * A client's way to its new number (D-1117). `tests/new_number_test.py` owns the steps; here: each
 * step is one sentence and one button, the operator sees whose turn it is and presses once, and
 * documents leave only through the confirmed press.
 */

const ADMIN = { user_id: "a1", realm: "admin", role: "operator", impersonating: false };
const account = (engine: string, label: string) => ({
  engine,
  label,
  in_use: false,
  buying_blocked: null,
  answering_blocked: null,
});

function board(clients = JOURNEYS, extra: Routes = {}): Routes {
  const list = { clients, total: clients.length };
  return {
    "/v1/admin/me": { ...ADMIN, permissions: ["org:read", "admin:tenants"] },
    "/v1/admin/numbers/accounts": [account("pipecat", "our own call loop")],
    [NEW_NUMBERS_PATH]: list,
    [`${NEW_NUMBERS_PATH}?engine=pipecat`]: list,
    ...extra,
  };
}

async function ready(name: string): Promise<HTMLElement> {
  const button = await screen.findByRole("button", { name });
  await waitFor(() => expect(button.matches(":disabled")).toBe(false));
  return button;
}

describe("the operator's list of new numbers", () => {
  it("gives each client one next action and says whose turn it is", async () => {
    renderAdminPage(<NewNumbersPage />, board([...JOURNEYS, journey("t6", "Om Foods", "number")]));
    const list = await screen.findByRole("list", { name: "Clients" });
    const rows = within(list).getAllByRole("listitem");
    expect(rows).toHaveLength(6);
    expect(within(rows[0]!).getByText("Our turn")).toBeTruthy();
    expect(within(rows[0]!).getByRole("button", { name: "Put it right: Lakshmi Traders" })).toBeTruthy();
    expect(
      screen.getByRole("link", { name: "Get its number: Om Foods" }).getAttribute("href"),
    ).toBe("/admin/tenants/t6/numbers?add=pipecat");
    expect(screen.getByRole("button", { name: "Write again: Kiran Estates" })).toBeTruthy();
    await expectNoA11yViolations(list, "the list of new numbers");
  });

  it("writes to the clients not told yet, by their ids, after a confirmation", async () => {
    const { calls } = renderAdminPage(
      <NewNumbersPage />,
      board(JOURNEYS, { [`POST ${NEW_NUMBERS_PATH}/tell`]: { told: 2, passed_over: 0 } }),
    );
    fireEvent.click(await ready("Write to all 2"));
    const dialog = await screen.findByRole("dialog", { name: "Write to 2 clients?" });
    expect(calls.some((call) => call.method === "POST")).toBe(false);
    fireEvent.click(within(dialog).getByRole("button", { name: "Write to them" }));
    await waitFor(() => {
      const sent = calls.find((call) => call.path.endsWith("/tell"));
      expect(JSON.parse(sent?.body ?? "null")).toEqual({
        tenant_ids: ["t2", "t4"],
        engine: "pipecat",
      });
    });
  });

  it("moves a client planned on the other platform to this one, while nothing is filed", async () => {
    const elsewhere = journey("t9", "Om Foods", "business", {
      engine: "bolna",
      can_change_engine: true,
    });
    const { calls } = renderAdminPage(
      <NewNumbersPage />,
      board([elsewhere], { [`PUT ${NEW_NUMBERS_PATH}/t9/engine`]: elsewhere }),
    );
    expect(await screen.findByText(/Planned for Bolna/)).toBeTruthy();
    fireEvent.click(await ready("Plan it here instead: Om Foods"));
    await waitFor(() => {
      const sent = calls.find((call) => call.path.endsWith("/t9/engine"));
      expect(JSON.parse(sent?.body ?? "null")).toEqual({ engine: "pipecat" });
    });
  });

  it("shows what leaves and why it was turned down, and sends it with the confirmation", async () => {
    const path = `${NEW_NUMBERS_PATH}/t3`;
    const { calls } = renderAdminPage(
      <NewNumbersPage />,
      board(JOURNEYS, {
        [`${path}?engine=pipecat`]: detailOf(REJECTED),
        [`POST ${path}/application`]: journey("t3", "Lakshmi Traders", "approval"),
        [`POST ${NEW_NUMBERS_PATH}/tell`]: { told: 1, passed_over: 0 },
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Put it right: Lakshmi Traders" }));
    const drawer = await screen.findByRole("dialog", { name: "Documents" });
    expect(await within(drawer).findByText(/Business name differs/)).toBeTruthy();
    expect(within(drawer).getByText("Lakshmi Traders Private Limited")).toBeTruthy();
    expect(within(drawer).getByText(/Plivo also asks for: Incorporation or Udyam/)).toBeTruthy();
    fireEvent.click(within(drawer).getByRole("button", { name: "Send to Plivo" }));
    await waitFor(() => {
      const sent = calls.find((call) => call.path === `${path}/application`);
      const header = sent?.headers["X-Confirm-Action"] ?? sent?.headers["x-confirm-action"];
      expect(header).toBe(sendPapersConfirmation("t3", "pipecat"));
      expect(JSON.parse(sent?.body ?? "null")).toEqual({ engine: "pipecat" });
    });
  });

  it("says a suspension holds the client's calls out, and Check now clears it, whatever its step", async () => {
    const application = {
      status: "suspended",
      reference: "app-1",
      by_hand: false,
      by_itself: false,
      reason: null,
      sent_at: "2026-12-10T06:00:00Z",
      checked_at: "2026-12-12T06:00:00Z",
      account_reference: null,
    } as const;
    const done = journey("t7", "Om Foods", "done", { application });
    const { calls } = renderAdminPage(
      <NewNumbersPage />,
      board([done], { [`POST ${NEW_NUMBERS_PATH}/t7/application/check`]: done }),
    );
    const row = await screen.findByText(/calls out are held/);
    const item = row.closest("li")!;
    expect(within(item).getByText("Our turn")).toBeTruthy();
    expect(within(item).getByRole("button", { name: "Documents: Om Foods" })).toBeTruthy();
    fireEvent.click(await ready("Check now: Om Foods"));
    await waitFor(() =>
      expect(
        calls.some((call) => call.method === "POST" && call.path.endsWith("/t7/application/check")),
      ).toBe(true),
    );
  });

  it("opens the documents of a client that has no number yet, from its address", async () => {
    window.history.pushState({}, "", "/admin/new-numbers?client=t8");
    const unlisted = journey("t8", "Vani Schools", "send", { old_numbers: [] });
    renderAdminPage(
      <NewNumbersPage />,
      board([], { [`${NEW_NUMBERS_PATH}/t8?engine=pipecat`]: detailOf(unlisted) }),
    );
    const drawer = await screen.findByRole("dialog", { name: "Documents" });
    expect(await within(drawer).findByText("For Vani Schools.")).toBeTruthy();
    expect(await within(drawer).findByRole("button", { name: "Send to Plivo" })).toBeTruthy();
  });

  it("says the business is not verified yet, and opens where that is done", async () => {
    window.history.pushState({}, "", "/admin/new-numbers?client=t8");
    const unlisted = journey("t8", "Vani Schools", "business", { old_numbers: [] });
    renderAdminPage(
      <NewNumbersPage />,
      board([], { [`${NEW_NUMBERS_PATH}/t8?engine=pipecat`]: detailOf(unlisted, { papers: [] }) }),
    );
    const link = await screen.findByRole("link", { name: "Open its verification" });
    expect(link.getAttribute("href")).toBe("/admin/tenants/t8/kyc");
  });

  it("says papers went by themselves, and leaves an approved client to choose its number", async () => {
    const sent = {
      status: "submitted",
      reference: "app-1",
      by_hand: false,
      by_itself: true,
      reason: null,
      sent_at: "2026-12-19T06:00:00Z",
      checked_at: null,
      account_reference: null,
    } as const;
    const waiting = journey("t1", "Sri Clinic", "approval", { application: sent });
    const choosing = journey("t2", "Asha Motors", "number", { turn: "client" });
    renderAdminPage(
      <NewNumbersPage />,
      board([waiting, choosing], { [`${NEW_NUMBERS_PATH}/t1?engine=pipecat`]: detailOf(waiting) }),
    );
    expect(await screen.findByText(/went by themselves and are being checked/)).toBeTruthy();
    expect(screen.getByText(/It can choose its number/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Write to the client: Asha Motors" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Get its number: Asha Motors" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Documents: Sri Clinic" }));
    expect(await screen.findByText(/^Sent by itself/)).toBeTruthy();
  });

  it.each([
    [{ by_hand: true }, /^Filed by hand/],
    [{ by_hand: false }, /^Sent by one of us/],
  ] as const)("says who sent papers that did not go by themselves (%o)", async (by, says) => {
    const client = journey("t3", "Lakshmi Traders", "fix", {
      application: { ...REJECTED.application!, ...by },
    });
    renderAdminPage(
      <NewNumbersPage />,
      board([client], { [`${NEW_NUMBERS_PATH}/t3?engine=pipecat`]: detailOf(client) }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Put it right: Lakshmi Traders" }));
    expect(await screen.findByText(says)).toBeTruthy();
  });

  it("holds the send where the account must have a certificate we lack", async () => {
    const client = journey("t1", "Sri Clinic", "send", { account: "bolna", account_label: "Bolna" });
    renderAdminPage(
      <NewNumbersPage />,
      board([client], {
        [`${NEW_NUMBERS_PATH}/t1?engine=pipecat`]: detailOf(client, {
          wanted: [
            { name: "Certificate of Incorporation", certificate: "registration", must: true, on_file: false },
          ],
        }),
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Send its documents: Sri Clinic" }));
    const send = await screen.findByRole("button", { name: "Send to Bolna" });
    expect(send.matches(":disabled")).toBe(true);
  });

  it("gives the values to type and records the result where nothing is sent from here", async () => {
    const client = journey("t1", "Sri Clinic", "send", {
      account: "exotel",
      account_label: "Exotel",
      sends: false,
    });
    const path = `${NEW_NUMBERS_PATH}/t1`;
    const { calls } = renderAdminPage(
      <NewNumbersPage />,
      board([client], {
        [`${path}?engine=pipecat`]: detailOf(client, { wanted: [] }),
        [`PUT ${path}/application`]: journey("t1", "Sri Clinic", "number"),
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Send its documents: Sri Clinic" }));
    const drawer = await screen.findByRole("dialog", { name: "Documents" });
    expect(await within(drawer).findByText("What to give Exotel")).toBeTruthy();
    expect(within(drawer).getByRole("button", { name: "Copy gst number" })).toBeTruthy();
    expect(within(drawer).queryByRole("button", { name: /^Send to/ })).toBeNull();
    const record = within(drawer).getByRole("button", { name: "Record it" });
    await waitFor(() => expect(record.matches(":disabled")).toBe(false));
    fireEvent.click(record);
    await waitFor(() => {
      const sent = calls.find((call) => call.method === "PUT");
      expect(JSON.parse(sent?.body ?? "null")).toEqual({
        engine: "pipecat",
        status: "accepted",
        reference: null,
        reason: null,
      });
    });
  });
});

const OWNER: Me = {
  impersonating: false,
  withheld_acts: [],
  permissions: ["calls:read", "leads:read", "org:read", "org:manage", "wallet:read"],
  realm: "client",
  role: "owner",
  user_id: "user_1",
  organization: null,
};
/** Where one account of ours holds every client's numbers, so none is bought on this screen. */
const NOT_SOLD_HERE = {
  available: false,
  paid: true,
  trial: null,
  step: null,
  blocker: null,
  kyc_status: null,
  business_status: null,
  business_review_note: null,
  business_submitted_at: null,
  inr_per_month: null,
};

function phone(task: NewNumber, extra: Routes = {}): Routes {
  return {
    "/v1/me": OWNER,
    ...NO_FORWARDING_ROUTES,
    ...PHONE_NUMBERS_SETTINGS_ROUTES,
    "/v1/campaigns/numbers": [],
    "/v1/agents": [],
    "/v1/numbers/own/status": NOT_SOLD_HERE,
    [NEW_NUMBER_PATH]: task,
    ...extra,
  };
}

/** Where the business buys its own number on this screen (D-1134). */
const SOLD_HERE = {
  ...NOT_SOLD_HERE,
  available: true,
  step: "business_details",
  blocker: "business_details_not_approved",
  kyc_status: "verified",
  business_status: "submitted",
  business_submitted_at: "2026-12-19T05:30:00Z",
  business_review_takes: "minutes",
  inr_per_month: "499.00",
};

describe("a business that buys its own number", () => {
  it("shows the check under way on the buying screen, and not a second task beside it", async () => {
    const { container } = await renderClientPage(
      <PhoneNumberPage />,
      phone(newNumber("waiting"), { "/v1/numbers/own/status": SOLD_HERE }),
    );
    expect(await screen.findByText("Being checked. Usually a few minutes.")).toBeTruthy();
    expect(screen.getByText(/keeps working until the new one is ready/)).toBeTruthy();
    expect(screen.queryByText("Your new number")).toBeNull();
    expect(container.textContent).not.toMatch(/Plivo|Exotel|Bolna/);
    await expectNoA11yViolations(container, "its papers being checked");
  });

  it("goes straight to choosing once approved, and keeps our note", async () => {
    await renderClientPage(
      <PhoneNumberPage />,
      phone(newNumber("choose", { old_numbers: [], note: "Pick a Hyderabad one." }), {
        "/v1/numbers/own/status": { ...SOLD_HERE, step: "ready", blocker: null, business_status: "accepted" },
        "/v1/numbers/own/cities": [{ name: "Hyderabad", available: 4 }],
      }),
    );
    expect(await screen.findByRole("heading", { name: "Choose a number" })).toBeTruthy();
    expect(screen.getByRole("option", { name: "Hyderabad (4 free)" })).toBeTruthy();
    expect(screen.getByText("Pick a Hyderabad one.")).toBeTruthy();
  });

  it("asks for a fresh certificate when the one sent was not accepted", async () => {
    await renderClientPage(
      <PhoneNumberPage />,
      phone(
        newNumber("certificate", { certificate: "registration", note: "The certificate we sent was not accepted." }),
        { "/v1/numbers/own/status": { ...SOLD_HERE, business_status: "rejected" } },
      ),
    );
    expect(await screen.findByText("We need your company or Udyam certificate.")).toBeTruthy();
    expect(screen.getByText("The certificate we sent was not accepted.")).toBeTruthy();
    // One thing to do: the three steps are not drawn under it.
    expect(screen.queryByText("Ask us to correct them")).toBeNull();
  });
});

describe("the client's new number", () => {
  it("asks for one where none is sold on the screen, and the task starts", async () => {
    const { calls } = await renderClientPage(
      <PhoneNumberPage />,
      phone(newNumber("not_started", { old_numbers: [] }), {
        [`POST ${NEW_NUMBER_PATH}/start`]: newNumber("business", { old_numbers: [] }),
      }),
    );
    fireEvent.click(await ready("Ask for a number"));
    expect(await screen.findByRole("link", { name: "Verify your business" })).toBeTruthy();
    expect(screen.getByText("Step 1 of 4")).toBeTruthy();
    expect(calls.filter((call) => call.method === "POST")).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Ask for a number" })).toBeNull();
  });

  it("offers the new one to a business whose numbers are where calls no longer run", async () => {
    const old = {
      id: "num-1",
      e164: "+918035001234",
      series: "standard",
      dlt_status: "pending",
      supplied_by_us: true,
      answerable: false,
    };
    await renderClientPage(
      <PhoneNumberPage />,
      phone(newNumber("not_started"), { "/v1/campaigns/numbers": [old] }),
    );
    expect(await ready("Ask for a number")).toBeTruthy();
    expect(screen.queryByText("Need another number?")).toBeNull();
  });

  it.each<[string, NewNumber, RegExp]>([
    ["waits, and says the old number works", newNumber("waiting"), /keeps working until the new one is ready/],
    [
      "has its number, and keeps giving out the old one",
      newNumber("waiting", { e164: "+918047110001" }),
      /Keep giving people/,
    ],
    ["shows our own words", newNumber("certificate", { certificate: "gst", note: "The 2026 one." }), /The 2026 one/],
  ])("%s", async (_what, task, says) => {
    const { container } = await renderClientPage(<PhoneNumberPage />, phone(task));
    expect(await screen.findByText(says)).toBeTruthy();
    // White label (D-679).
    expect(container.textContent).not.toMatch(/Plivo|Exotel|Bolna/);
    await expectNoA11yViolations(container, _what);
  });

  it("moves an existing number first, and only then takes the client's word", async () => {
    const line = WITH_LINE.lines[0]!;
    const fresh = { id: "new-1", e164: "+918047110001", answering: true };
    const { calls } = await renderClientPage(
      <PhoneNumberPage />,
      phone(
        newNumber("callers", {
          e164: fresh.e164,
          forwarded: [{ id: line.id, e164: line.e164, reaches_new: false }],
        }),
        {
          "/v1/forwarding": { ...WITH_LINE, whyb_numbers: [fresh, ...WITH_LINE.whyb_numbers] },
          [`PATCH /v1/forwarding/lines/${line.id}`]: { ...line, whyb_number_id: fresh.id },
        },
      ),
    );
    const told = await screen.findByRole("button", { name: /My callers have it/ });
    expect(told.matches(":disabled, [aria-disabled=true]")).toBe(true);
    fireEvent.click(await ready("Send it to the new number"));
    await waitFor(() => {
      const sent = calls.find((call) => call.method === "PATCH");
      expect(JSON.parse(sent?.body ?? "null").whyb_number_id).toBe(fresh.id);
    });
  });

  it("says so when the existing number it waits for could not be read", async () => {
    const line = WITH_LINE.lines[0]!;
    await renderClientPage(
      <PhoneNumberPage />,
      phone(
        newNumber("callers", {
          e164: "+918047110001",
          forwarded: [{ id: line.id, e164: line.e164, reaches_new: false }],
        }),
        { "/v1/forwarding": problem(500, { title: "Not now", detail: "We could not read your number.", kind: "internal", retryable: true }) },
      ),
    );
    expect(await screen.findByText("We could not read your number.", undefined, { timeout: 9_000 })).toBeTruthy();
  }, 15_000);

  it("asks once more before the old number stops", async () => {
    const { calls } = await renderClientPage(
      <PhoneNumberPage />,
      phone(newNumber("callers", { e164: "+918047110001" }), {
        [`POST ${NEW_NUMBER_PATH}/callers-told`]: newNumber("done", { e164: "+918047110001" }),
      }),
    );
    fireEvent.click(await ready("My callers have it"));
    const dialog = await screen.findByRole("dialog");
    expect(calls.some((call) => call.method === "POST")).toBe(false);
    fireEvent.click(within(dialog).getByRole("button", { name: "Yes, they have it" }));
    await waitFor(() => expect(calls.some((c) => c.path.endsWith("/callers-told"))).toBe(true));
    await waitFor(() => expect(screen.queryByText("Your new number")).toBeNull());
  });
});
