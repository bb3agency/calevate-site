import { fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import WhatsAppAdminPage from "@/app/admin/ops/whatsapp/page";
import IntegrationsPage from "@/app/c/[slug]/integrations/page";
import { blankAtEdge, blanksInOrder, halfBlank } from "@/app/c/[slug]/integrations/whatsapp/Templates";
import { WHATSAPP_ANCHOR, fillTemplate, templateNameFrom, whatsappConnectPath } from "@/lib/api/whatsapp";
import { isMetaOrigin, readSessionMessage } from "@/lib/facebookSignup";

import {
  ACCOUNT,
  ADMIN_WHATSAPP,
  TEMPLATES,
  WHATSAPP_CONNECTED,
  WHATSAPP_OFF,
  WHATSAPP_READY,
} from "./fixtures/whatsapp";
import { problem, renderAdminPage, renderClientPage, type Routes } from "./harness";

// Meta's window runs on facebook.com; here it answers as if the owner finished it.
vi.mock("@/lib/facebookSignup", async (original) => ({
  ...(await original<typeof import("@/lib/facebookSignup")>()),
  runEmbeddedSignup: vi.fn(async () => ({
    kind: "finished",
    result: {
      code: "meta-code",
      event: "FINISH",
      waba_id: "1111",
      phone_number_id: "2222",
      business_id: "3333",
    },
  })),
}));

const OWNER = {
  user_id: "u1",
  realm: "client",
  role: "owner",
  permissions: ["org:read", "org:manage"],
  impersonating: false,
  withheld_acts: [],
  organization: { id: "o1", name: "Lakshmi Traders", slug: "acme", status: "active" },
};

/** Connected, with a standard template still unsent: the server stamps the set only once every one has gone. */
const UNSEEDED = { ...WHATSAPP_CONNECTED, accounts: [{ ...ACCOUNT, templates_submitted: false }] };

const SIGNUP = {
  state: "state-1",
  app_id: "123456",
  config_id: "654321",
  graph_version: "v25.0",
  extras: { setup: {} },
};

function routes(over: Routes = {}): Routes {
  return {
    "/v1/me": OWNER,
    "/v1/integrations/credentials": [],
    "/v1/integrations/connections/status": {
      google_calendar: false,
      google_sheets: false,
      zoho_crm: false,
      hubspot: false,
    },
    "/v1/integrations/endpoints": [],
    "/v1/integrations/deliveries": [],
    "/v1/integrations/events": { events: ["lead.created"], sheets_delivery_available: false },
    "/v1/whatsapp": WHATSAPP_OFF,
    ...over,
  };
}

describe("Meta's window messages", () => {
  it("are read only from facebook.com and its subdomains", () => {
    expect(isMetaOrigin("https://www.facebook.com")).toBe(true);
    expect(isMetaOrigin("https://facebook.com")).toBe(true);
    expect(isMetaOrigin("https://evilfacebook.com")).toBe(false);
    expect(isMetaOrigin("http://www.facebook.com")).toBe(false);
    const data = JSON.stringify({
      type: "WA_EMBEDDED_SIGNUP",
      event: "FINISH",
      data: { waba_id: "1", phone_number_id: "2", business_id: "3" },
    });
    expect(readSessionMessage("https://www.facebook.com", data)?.waba_id).toBe("1");
    expect(readSessionMessage("https://evilfacebook.com", data)).toBeNull();
    expect(readSessionMessage("https://www.facebook.com", "{not json")).toBeNull();
  });
});

describe("template rules the owner can fix before Meta sees them", () => {
  it("refuses a blank at either end and blanks out of order", () => {
    expect(blankAtEdge("{{1}}, your order is ready.")).toBe(true);
    expect(blankAtEdge("Your order is ready, {{1}}.")).toBe(true);
    expect(blankAtEdge("Your order is ready, {{1}}. Thank you.")).toBe(false);
    expect(blanksInOrder("Hi {{1}}, it is {{2}}.")).toBe(true);
    expect(blanksInOrder("Hi {{2}}.")).toBe(false);
  });

  it("refuses a blank missing a bracket, which Meta returns as malformed", () => {
    for (const body of ["Hi {1}, thanks.", "Hi {{1}, thanks.", "Hi {1}}, thanks."]) {
      expect(halfBlank(body)).toBe(true);
    }
    expect(halfBlank("Hi {{1}}, your {{2}} is ready.")).toBe(false);
  });

  it("names the template the way Meta accepts and previews it with the examples", () => {
    expect(templateNameFrom("Order ready!")).toBe("order_ready");
    expect(fillTemplate("Hi {{1}}, thank you.", ["Ravi"])).toBe("Hi Ravi, thank you.");
  });
});

describe("Integrations > WhatsApp", () => {
  it("is the place a Connect WhatsApp link elsewhere lands on", async () => {
    await renderClientPage(<IntegrationsPage />, routes());
    const section = await screen.findByRole("heading", { name: "WhatsApp from your own number" });
    expect(section.closest(`#${WHATSAPP_ANCHOR}`)).not.toBeNull();
    expect(whatsappConnectPath("acme")).toBe(`/c/acme/integrations#${WHATSAPP_ANCHOR}`);
  });

  it("shows the provider guides, not a dead button, until Meta is set up", async () => {
    await renderClientPage(<IntegrationsPage />, routes());
    expect(await screen.findByText("Connecting through Meta is not switched on yet.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Connect WhatsApp" })).toBeNull();
    expect(screen.getByLabelText("Menu path: Manage, then API Key")).toBeTruthy();
    fireEvent.click(screen.getByRole("radio", { name: "Interakt" }));
    expect(screen.getByLabelText("Menu path: Settings, then Developer Settings")).toBeTruthy();
  });

  it("asks how the business uses WhatsApp, and hides the Business app choice while coexistence is off", async () => {
    await renderClientPage(
      <IntegrationsPage />,
      routes({ "/v1/whatsapp": WHATSAPP_READY, "POST /v1/whatsapp/signup": SIGNUP }),
    );
    expect(await screen.findByText("I'm new to WhatsApp Business")).toBeTruthy();
    expect(screen.queryByText("I use the WhatsApp Business app and want to keep it")).toBeNull();
    fireEvent.click(screen.getByText("I'm new to WhatsApp Business"));
    expect(screen.getByText(/A card for Meta, which bills per message. We add nothing./)).toBeTruthy();
    expect(screen.getByRole("link", { name: "See Meta’s prices" }).getAttribute("href")).toContain(
      "developers.facebook.com",
    );
  });

  it("connects through Meta and shows the PIN once", async () => {
    const { calls } = await renderClientPage(
      <IntegrationsPage />,
      routes({
        "/v1/whatsapp": WHATSAPP_READY,
        "POST /v1/whatsapp/signup": SIGNUP,
        "POST /v1/whatsapp/connect": { account: ACCOUNT, pin: "482913", failed_step: null },
        "/v1/whatsapp/templates": TEMPLATES,
      }),
    );
    fireEvent.click(await screen.findByText("I'm new to WhatsApp Business"));
    const connectButton = screen.getByRole("button", { name: "Connect WhatsApp" });
    // Enabled once the state and Meta's SDK are prepared, so the click opens the window at once.
    await waitFor(() => expect(connectButton.hasAttribute("disabled")).toBe(false));
    fireEvent.click(connectButton);
    expect(await screen.findByText("482913")).toBeTruthy();
    const connect = calls.find((c) => c.path === "/v1/whatsapp/connect");
    await waitFor(() => expect(connect).toBeTruthy());
    expect(JSON.parse(connect?.body ?? "{}")).toMatchObject({ state: "state-1", code: "meta-code", waba_id: "1111" });
  });

  it("lets the owner retry when getting ready for Meta failed", async () => {
    let failing = true;
    await renderClientPage(
      <IntegrationsPage />,
      routes({
        "/v1/whatsapp": WHATSAPP_READY,
        "POST /v1/whatsapp/signup": () =>
          failing
            ? problem(503, { type: "about:blank", title: "Unavailable", status: 503, detail: "Could not get ready.", retryable: true })
            : SIGNUP,
      }),
    );
    fireEvent.click(await screen.findByText("I'm new to WhatsApp Business"));
    await screen.findByText("Could not get ready.");
    const connectButton = screen.getByRole("button", { name: "Connect WhatsApp" });
    expect(connectButton.hasAttribute("disabled")).toBe(true);
    failing = false;
    fireEvent.click(screen.getByRole("button", { name: /try again/i }));
    await waitFor(() => expect(connectButton.hasAttribute("disabled")).toBe(false));
  });

  it("shows a connected number with its templates in words", async () => {
    await renderClientPage(
      <IntegrationsPage />,
      routes({ "/v1/whatsapp": WHATSAPP_CONNECTED, "/v1/whatsapp/templates": TEMPLATES }),
    );
    expect(await screen.findByText("Lakshmi Traders")).toBeTruthy();
    // The sign-in buttons carry a hidden "Connected" success face; the status pill is the one shown.
    expect(screen.getAllByText("Connected").filter((el) => !el.closest("[aria-hidden]"))).toHaveLength(1);
    expect(await screen.findByText("Payment link")).toBeTruthy();
    expect(screen.getAllByText("Approved").length).toBeGreaterThan(0);
    expect(screen.getByText("Rejected by Meta")).toBeTruthy();
    // Every standard template reached Meta, so there is nothing to send again.
    expect(screen.queryByRole("button", { name: /Send them again/ })).toBeNull();
  });

  it("offers to send again a standard template that never reached Meta", async () => {
    let finished = 0;
    const unsent = TEMPLATES.map((t, i) => (i === 0 ? { ...t, status: "submit_failed" } : t));
    await renderClientPage(
      <IntegrationsPage />,
      routes({
        "/v1/whatsapp": UNSEEDED,
        "/v1/whatsapp/templates": unsent,
        [`POST /v1/whatsapp/accounts/${ACCOUNT.id}/finish`]: () => {
          finished += 1;
          return { account: ACCOUNT, pin: null, failed_step: null };
        },
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: /Send them again/ }));
    await waitFor(() => expect(finished).toBe(1));
  });

  it("says why sending the standard templates again was refused, beside the button", async () => {
    const unsent = TEMPLATES.map((t, i) => (i === 0 ? { ...t, status: "submit_failed" } : t));
    await renderClientPage(
      <IntegrationsPage />,
      routes({
        "/v1/whatsapp": UNSEEDED,
        "/v1/whatsapp/templates": unsent,
        [`POST /v1/whatsapp/accounts/${ACCOUNT.id}/finish`]: problem(422, {
          title: "This WhatsApp account is disconnected.",
          detail: "This WhatsApp account is disconnected.",
        }),
      }),
    );
    const button = await screen.findByRole("button", { name: /Send them again/ });
    fireEvent.click(button);
    const row = button.parentElement as HTMLElement;
    await waitFor(() => expect(row.textContent).toContain("This WhatsApp account is disconnected."));
  });

  it("sends an unsent template of the owner's again as written, without typing it twice", async () => {
    let answer = "submit_failed";
    const own = { ...TEMPLATES[1], status: "submit_failed", rejection_code: "meta_2" };
    const { calls } = await renderClientPage(
      <IntegrationsPage />,
      routes({
        "/v1/whatsapp": WHATSAPP_CONNECTED,
        "/v1/whatsapp/templates": [own],
        "POST /v1/whatsapp/templates": () => ({ ...own, status: answer }),
      }),
    );
    const again = await screen.findByRole("button", { name: "Send order ready to Meta again" });
    fireEvent.click(again);
    // Answered, but Meta still did not take it: never shown as sent.
    expect(await screen.findByText("Meta did not take it. Try again in a few minutes.")).toBeTruthy();
    answer = "pending";
    fireEvent.click(again);
    await waitFor(() => expect(screen.queryByText("Meta did not take it. Try again in a few minutes.")).toBeNull());
    const sent = calls.filter((c) => c.method === "POST" && c.path === "/v1/whatsapp/templates");
    expect(JSON.parse(sent[0]?.body ?? "{}")).toEqual({
      account_id: ACCOUNT.id,
      name: "order_ready",
      language: "en",
      category: "UTILITY",
      body: own.body,
      variables: own.variables,
    });
  });

  it("shows the refusal when the server will not take the template again", async () => {
    const own = { ...TEMPLATES[1], category: "MARKETING", status: "submit_failed" };
    await renderClientPage(
      <IntegrationsPage />,
      routes({
        "/v1/whatsapp": WHATSAPP_CONNECTED,
        "/v1/whatsapp/templates": [own],
        "POST /v1/whatsapp/templates": problem(409, { title: "Exists", detail: "A template with this name already exists." }),
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Send order ready to Meta again" }));
    expect(await screen.findByText("A template with this name already exists.")).toBeTruthy();
  });

  it("says why a title in another script holds Send back", async () => {
    await renderClientPage(
      <IntegrationsPage />,
      routes({ "/v1/whatsapp": WHATSAPP_CONNECTED, "/v1/whatsapp/templates": TEMPLATES }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Add a template" }));
    fireEvent.change(screen.getByLabelText(/What is this message for/), { target: { value: "ఆర్డర్ సిద్ధం" } });
    expect(screen.getByText("Use English letters. The message can be in any language.")).toBeTruthy();
  });

  it("shows the PIN when the set-up step after connecting is what registered the number", async () => {
    const stuck = { ...ACCOUNT, status: "needs_attention", registered: false, setup_error: "whatsapp_register_failed" };
    let step: string | null = "register";
    await renderClientPage(
      <IntegrationsPage />,
      routes({
        "/v1/whatsapp": { ...WHATSAPP_CONNECTED, accounts: [stuck] },
        "/v1/whatsapp/templates": TEMPLATES,
        [`POST /v1/whatsapp/accounts/${ACCOUNT.id}/finish`]: () => ({
          account: stuck,
          pin: step ? null : "551904",
          failed_step: step,
        }),
      }),
    );
    const finish = await screen.findByRole("button", { name: /Finish set-up/ });
    fireEvent.click(finish);
    expect(await screen.findByText("Meta still refused one step. Try again in a few minutes.")).toBeTruthy();
    expect(screen.queryByText("Save your WhatsApp PIN now")).toBeNull();
    step = null;
    fireEvent.click(finish);
    expect(await screen.findByText("551904")).toBeTruthy();
  });
});

describe("Admin > Clients' WhatsApp", () => {
  it("counts this week's connections against Meta's limit", async () => {
    renderAdminPage(<WhatsAppAdminPage />, {
      "/v1/admin/whatsapp": ADMIN_WHATSAPP,
      "/v1/admin/me": {
        user_id: "admin-1",
        realm: "admin",
        role: "superadmin",
        permissions: ["admin:tenants"],
        impersonating: false,
      },
    });
    expect(await screen.findByText("of 10 used")).toBeTruthy();
    expect(screen.getByText("3")).toBeTruthy();
    // The client, then the number's own verified name, each on its own line.
    expect(screen.getAllByText("Lakshmi Traders", { selector: "p" })).toHaveLength(2);
  });

  it("asks nothing it can only be refused when the admin may not read clients' WhatsApp", async () => {
    const { calls } = renderAdminPage(<WhatsAppAdminPage />, {
      "/v1/admin/whatsapp": problem(403, { title: "Forbidden", detail: "Not allowed to read this." }),
      "/v1/admin/me": {
        user_id: "admin-2",
        realm: "admin",
        role: "support",
        permissions: ["ops:manage"],
        impersonating: false,
      },
    });
    expect(await screen.findByText(/read clients' WhatsApp/)).toBeTruthy();
    // Settle any request the screen fires, then check the restriction stands alone: no
    // refusal box under it and no read sent.
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(screen.queryByText("Not allowed to read this.")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(calls.some((call) => call.path === "/v1/admin/whatsapp")).toBe(false);
  });
});
