import { fireEvent, screen, within } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import WhatsAppAdminPage from "@/app/admin/ops/whatsapp/page";
import { KindFields, type KindDraft } from "@/app/c/[slug]/agents/actions/KindFields";
import IntegrationsPage from "@/app/c/[slug]/integrations/page";
import { useFormValidation } from "@/components/formValidation";
import type { Session } from "@/lib/api/client";
import { limitLabel, qualityLabel, rejectionReason, sendErrorWords } from "@/lib/api/whatsapp";

import { ACCOUNT, ADMIN_WHATSAPP, TEMPLATES, WHATSAPP_CONNECTED } from "./fixtures/whatsapp";
import { renderAdminPage, renderClientPage, type Routes } from "./harness";

vi.mock("@/lib/facebookSignup", async (original) => ({
  ...(await original<typeof import("@/lib/facebookSignup")>()),
  prepareEmbeddedSignup: vi.fn(async () => undefined),
  runEmbeddedSignup: vi.fn(async () => ({ kind: "cancelled", step: null })),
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
    "/v1/whatsapp/templates": TEMPLATES,
    ...over,
  };
}

function withAccount(over: Partial<typeof ACCOUNT>): Routes {
  return routes({ "/v1/whatsapp": { ...WHATSAPP_CONNECTED, accounts: [{ ...ACCOUNT, ...over }] } });
}

describe("words for Meta's codes", () => {
  it("reads the limit from the tier's own name, so a new tier needs no change", () => {
    expect(limitLabel("TIER_250")).toBe("Up to 250 new chats a day");
    expect(limitLabel("TIER_2K")).toBe("Up to 2,000 new chats a day");
    expect(limitLabel("TIER_100K")).toBe("Up to 1,00,000 new chats a day");
    expect(limitLabel("TIER_UNLIMITED")).toBe("No daily limit");
    expect(limitLabel("TIER_NOT_SET")).toBeNull();
    expect(limitLabel(null)).toBeNull();
  });

  it("never shows a raw code", () => {
    expect(qualityLabel("RED")).toEqual({ text: "Quality low", tone: "stop" });
    expect(qualityLabel("UNKNOWN")).toBeNull();
    expect(rejectionReason("FIRST_PAUSE")).toMatch(/paused it/);
    expect(rejectionReason("SOMETHING_NEW")).not.toMatch(/SOMETHING_NEW/);
    expect(sendErrorWords("131026")).toMatch(/not on WhatsApp/);
    expect(sendErrorWords("999")).toBe("Meta did not deliver it.");
  });
});

describe("Integrations > WhatsApp, connected", () => {
  it("shows the number's quality and limit as words", async () => {
    await renderClientPage(<IntegrationsPage />, withAccount({}));
    expect(await screen.findByText("Quality high")).toBeTruthy();
    expect(screen.getByText("Up to 250 new chats a day")).toBeTruthy();
    expect(screen.queryByText(/TIER_/)).toBeNull();
  });

  it("asks for a Reconnect, and only that, when Meta refuses the key", async () => {
    const view = await renderClientPage(<IntegrationsPage />, {
      ...withAccount({ status: "needs_attention", token_state: "invalid", setup_error: "whatsapp_token_invalid" }),
      "POST /v1/whatsapp/signup": {
        state: "state-1",
        app_id: "123456",
        config_id: "654321",
        graph_version: "v25.0",
        extras: { setup: {} },
      },
    });
    expect(await screen.findByText("Reconnect WhatsApp to keep sending")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Finish set-up/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Reconnect WhatsApp" }));
    expect(await screen.findByText("Pick the same business and the same number.")).toBeTruthy();
    const begun = view.calls.find((c) => c.method === "POST" && c.path === "/v1/whatsapp/signup");
    expect(JSON.parse(begun?.body ?? "{}")).toEqual({ choice: "reconnect" });
    fireEvent.click(screen.getByRole("button", { name: "Not now" }));
    expect(await screen.findByText("Reconnect WhatsApp to keep sending")).toBeTruthy();
  });

  it("names the day before which to reconnect when the key is about to end", async () => {
    await renderClientPage(
      <IntegrationsPage />,
      withAccount({ token_state: "expiring", token_expires_at: "2027-01-02T06:00:00Z" }),
    );
    expect(await screen.findByText(/Reconnect WhatsApp before Saturday, 2 January/)).toBeTruthy();
  });

  it("says what Meta did to the account and where to fix it", async () => {
    await renderClientPage(
      <IntegrationsPage />,
      withAccount({
        status: "needs_attention",
        account_alert: "RESTRICTED_BIZ_INITIATED_MESSAGING",
        account_alert_at: "2026-12-18T06:00:00Z",
      }),
    );
    expect(await screen.findByText("Meta has stopped your number starting chats for now.")).toBeTruthy();
    expect(screen.queryByText(/RESTRICTED_/)).toBeNull();
    // A restriction is not a set-up step: there is nothing to finish here.
    expect(screen.queryByRole("button", { name: /Finish set-up/ })).toBeNull();
  });

  it("says why the last message did not arrive until a later one does", async () => {
    const failed = {
      last_send_error: "131026",
      last_send_error_at: "2026-12-18T06:00:00Z",
      last_delivered_at: "2026-12-18T05:00:00Z",
    };
    const view = await renderClientPage(<IntegrationsPage />, withAccount(failed));
    expect(await screen.findByText(/The person is not on WhatsApp/)).toBeTruthy();
    view.unmount();
    await renderClientPage(
      <IntegrationsPage />,
      withAccount({ ...failed, last_delivered_at: "2026-12-18T07:00:00Z" }),
    );
    expect(await screen.findByText("Quality high")).toBeTruthy();
    expect(screen.queryByText(/The person is not on WhatsApp/)).toBeNull();
  });

  it("shows why a template was rejected or paused without opening it", async () => {
    const paused = { ...TEMPLATES[0], id: "t-paused", status: "paused", rejection_code: "FIRST_PAUSE" };
    await renderClientPage(
      <IntegrationsPage />,
      routes({
        "/v1/whatsapp": WHATSAPP_CONNECTED,
        "/v1/whatsapp/templates": [...TEMPLATES, paused],
      }),
    );
    expect(await screen.findByText(/Put words before the first blank/)).toBeTruthy();
    expect(screen.getByText("Customers blocked or reported it, so Meta paused it for now.")).toBeTruthy();
  });

  it("says when Meta counts a template as marketing", async () => {
    const moved = { ...TEMPLATES[0], category_changed_to: "MARKETING" };
    await renderClientPage(
      <IntegrationsPage />,
      routes({ "/v1/whatsapp": WHATSAPP_CONNECTED, "/v1/whatsapp/templates": [moved] }),
    );
    expect(await screen.findByText(/Meta now counts this as marketing/)).toBeTruthy();
  });
});

describe("a payment link's WhatsApp message", () => {
  const SESSION: Session = { orgSlug: "acme" };
  const START: KindDraft = {
    amount_mode: "asked",
    fixed_amount_inr: "",
    min_amount_inr: "1",
    max_amount_inr: "5000",
    expire_minutes: "1440",
    pay_description: "Your order",
    msg_provider: "meta_cloud",
    msg_credential_id: "",
    msg_template: "",
    msg_language: "en",
    msg_phone_number_id: "",
    msg_body_values: "",
  };
  let latest: KindDraft = START;

  function Editor() {
    const [draft, setDraft] = useState<KindDraft>(START);
    const valid = useFormValidation();
    latest = draft;
    return (
      <KindFields
        kind="payment_link"
        provider="razorpay"
        draft={draft}
        onChange={setDraft}
        session={SESSION}
        valid={valid}
      />
    );
  }

  it("is picked from approved templates, and WHYB Voice's own fills its blanks", async () => {
    await renderClientPage(<Editor />, routes({ "/v1/whatsapp": WHATSAPP_CONNECTED }));
    const select = await screen.findByRole("combobox", { name: "Message" });
    const option = within(select).getByRole("option", { name: /Payment link · Telugu/ });
    fireEvent.change(select, { target: { value: (option as HTMLOptionElement).value } });
    expect(latest.msg_template).toBe("whyb_payment_link");
    expect(latest.msg_language).toBe("te");
    expect(latest.msg_body_values).toBe("description, amount, link");
    // Rejected templates are not offered.
    expect(within(select).queryByRole("option", { name: /Order ready/i })).toBeNull();
    expect(screen.queryByLabelText("Phone number ID")).toBeNull();
  });
});

describe("Admin > Clients' WhatsApp", () => {
  it("shows each client's key and the Graph version's end date", async () => {
    const invalid = {
      ...ADMIN_WHATSAPP,
      clients: [
        {
          ...ADMIN_WHATSAPP.clients[0],
          accounts: [{ ...ADMIN_WHATSAPP.clients[0].accounts[0], token_state: "invalid" }],
        },
      ],
    };
    renderAdminPage(<WhatsAppAdminPage />, {
      "/v1/admin/whatsapp": invalid,
      "/v1/admin/me": {
        user_id: "admin-1",
        realm: "admin",
        role: "superadmin",
        permissions: ["admin:tenants"],
        impersonating: false,
      },
    });
    expect(await screen.findByText("Reconnect needed")).toBeTruthy();
    expect(screen.getByText("Meta Graph API v25.0")).toBeTruthy();
    expect(screen.getByText(/Served until 29 Jul 2028/)).toBeTruthy();
  });

  it("shows each number's quality and daily limit as words, not Meta's codes", async () => {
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
    expect(await screen.findByText("Up to 250 new chats a day")).toBeTruthy();
    expect(screen.getByText("Quality high")).toBeTruthy();
    expect(screen.queryByText(/TIER_/)).toBeNull();
  });
});
