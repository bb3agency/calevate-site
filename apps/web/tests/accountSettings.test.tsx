import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { type AlertLine, LowBalanceAlertPanel } from "@/app/c/[slug]/billing/LowBalanceAlertPanel";
import { EditEndpointDrawer } from "@/app/c/[slug]/integrations/EditEndpointDrawer";
import type { Endpoint } from "@/lib/api/integrations";
import { useClientSession } from "@/lib/api/session";

import { problem, renderClientPage } from "./harness";

/**
 * D-893 lane L6: the account settings a page and Pip share — a destination's events and
 * extras and the low-credit warning line. Each sends
 * exactly what the server's own model expects and says a refusal where it happened.
 */

const ME = {
  user_id: "u1",
  tenant_id: "t1",
  role: "owner",
  permissions: ["org:read", "org:manage", "billing:read", "wallet:read"],
  impersonating: false,
};

const ALLOWED = { allowed: true, reason: null, unknown: false };

const ENDPOINT: Endpoint = {
  id: "e1",
  kind: "webhook",
  url: "https://crm.example.com/hooks/whyb",
  events: ["lead.created"],
  active: true,
  secret_fingerprint: "ab12",
  include_recording_url: false,
  include_transcript: false,
  include_raw_transcript: false,
  include_raw_phone: false,
  auto_subscribe_new_events: false,
  managed_by_api_key: false,
  created_at: "2026-10-20T10:00:00Z",
  previous_secret_expires_at: null,
};

const CATALOGUE = ["lead.created", "lead.updated", "call.completed", "call.recording_ready"];

function EditHarness({ endpoint, onClose }: { endpoint: Endpoint; onClose: () => void }) {
  return (
    <EditEndpointDrawer
      endpoint={endpoint}
      catalogue={CATALOGUE}
      session={useClientSession()}
      write={ALLOWED}
      onClose={onClose}
    />
  );
}

describe("changing what a destination is sent", () => {
  it("opens on what it sends now and saves events with the transcript extra", async () => {
    let closed = false;
    const { calls } = await renderClientPage(
      <EditHarness endpoint={ENDPOINT} onClose={() => (closed = true)} />,
      {
        "/v1/me": ME,
        "PATCH /v1/integrations/endpoints/e1": { ...ENDPOINT, events: ["lead.created", "call.completed"] },
      },
    );
    expect((screen.getByRole("checkbox", { name: /lead\.created/ }) as HTMLInputElement).checked).toBe(true);
    await act(async () => {
      fireEvent.click(screen.getByRole("checkbox", { name: /call\.completed/ }));
    });
    await act(async () => {
      fireEvent.click(screen.getByRole("checkbox", { name: /The transcript, redacted/ }));
    });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
    });
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true));
    expect(JSON.parse(calls.find((c) => c.method === "PATCH")?.body ?? "{}")).toEqual({
      events: ["lead.created", "call.completed"],
      include_recording_url: false,
      include_transcript: true,
      include_raw_transcript: false,
    });
    await waitFor(() => expect(closed).toBe(true));
  });

  it("switches full phone numbers off, and offers no way to switch them on", async () => {
    const { calls } = await renderClientPage(
      <EditHarness endpoint={{ ...ENDPOINT, include_raw_phone: true }} onClose={() => undefined} />,
      {
        "/v1/me": ME,
        "PATCH /v1/integrations/endpoints/e1": { ...ENDPOINT, include_raw_phone: false },
      },
    );
    const box = screen.getByRole("checkbox", { name: /Full phone numbers/ }) as HTMLInputElement;
    expect(box.checked).toBe(true);
    await act(async () => {
      fireEvent.click(box);
    });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
    });
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true));
    expect(JSON.parse(calls.find((c) => c.method === "PATCH")?.body ?? "{}")).toMatchObject({
      events: ["lead.created"],
      include_raw_phone: false,
    });
  });

  it("does not offer full phone numbers to a destination that is not sent them", async () => {
    const { calls } = await renderClientPage(
      <EditHarness endpoint={ENDPOINT} onClose={() => undefined} />,
      { "/v1/me": ME, "PATCH /v1/integrations/endpoints/e1": ENDPOINT },
    );
    expect(screen.queryByRole("checkbox", { name: /Full phone numbers/ })).toBeNull();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
    });
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true));
    expect(JSON.parse(calls.find((c) => c.method === "PATCH")?.body ?? "{}")).not.toHaveProperty(
      "include_raw_phone",
    );
  });

  it("offers a spreadsheet events only, and keeps the drawer open on a refusal", async () => {
    const sheet: Endpoint = { ...ENDPOINT, kind: "google_sheets", url: "sheet-1" };
    await renderClientPage(<EditHarness endpoint={sheet} onClose={() => undefined} />, {
      "/v1/me": ME,
      "PATCH /v1/integrations/endpoints/e1": problem(422, {
        type: "https://whybvoice.com/problems/endpoint_inactive",
        title: "Nothing to change",
        detail: "This endpoint is switched off, so there is nothing to change.",
      }),
    });
    expect(screen.queryByRole("checkbox", { name: /call\.recording_ready/ })).toBeNull();
    expect(screen.queryByText(/The transcript, redacted/)).toBeNull();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
    });
    await screen.findByText(/switched off, so there is nothing to change/);
  });
});

const WALLET: AlertLine = {
  low_balance_threshold_inr: "200.00",
  low_balance_alert_chosen: false,
};

function AlertHarness({ wallet }: { wallet: AlertLine }) {
  return <LowBalanceAlertPanel session={useClientSession()} wallet={wallet} />;
}

describe("the low-credit warning", () => {
  it("names WHYB Voice's line and saves a new one as a decimal string", async () => {
    const { calls } = await renderClientPage(<AlertHarness wallet={WALLET} />, {
      "/v1/me": ME,
      "PUT /v1/billing/wallet/low-balance-alert": { threshold_inr: "750.00", chosen: true },
    });
    await screen.findByText(/WHYB Voice's usual line/);
    const box = screen.getByLabelText("Warn me below (₹)");
    fireEvent.change(box, { target: { value: "750" } });
    await act(async () => {
      fireEvent.click(await screen.findByRole("button", { name: "Save" }));
    });
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    expect(JSON.parse(calls.find((c) => c.method === "PUT")?.body ?? "{}")).toEqual({ threshold_inr: "750" });
  });

  it("offers no Save for the amount it already holds, typed without its paise", async () => {
    await renderClientPage(<AlertHarness wallet={WALLET} />, { "/v1/me": ME });
    const box = await screen.findByLabelText("Warn me below (₹)");
    fireEvent.change(box, { target: { value: "200" } });
    expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
    fireEvent.change(box, { target: { value: "250" } });
    expect(screen.getByRole("button", { name: "Save" })).toBeTruthy();
  });

  it("refuses commas and treats 0 as switching the warning off", async () => {
    await renderClientPage(<AlertHarness wallet={WALLET} />, { "/v1/me": ME });
    const box = await screen.findByLabelText("Warn me below (₹)");
    fireEvent.change(box, { target: { value: "1,000" } });
    expect(screen.getByText(/Digits only/)).toBeTruthy();
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(box, { target: { value: "0" } });
    expect(screen.getByText(/Only the warning that credit has run out/)).toBeTruthy();
  });

  it("returns a chosen line to WHYB Voice's", async () => {
    const { calls } = await renderClientPage(
      <AlertHarness wallet={{ ...WALLET, low_balance_threshold_inr: "750.00", low_balance_alert_chosen: true }} />,
      {
        "/v1/me": ME,
        "PUT /v1/billing/wallet/low-balance-alert": { threshold_inr: "200.00", chosen: false },
      },
    );
    await act(async () => {
      fireEvent.click(await screen.findByRole("button", { name: "Use WHYB Voice's" }));
    });
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    expect(JSON.parse(calls.find((c) => c.method === "PUT")?.body ?? "{}")).toEqual({ threshold_inr: null });
  });
});
