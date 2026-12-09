import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import AlertsPage from "@/app/c/[slug]/settings/alerts/page";
import { DAILY_SUMMARY_PATH } from "@/lib/api/proof";
import { WHATSAPP_ALERTS_PATH } from "@/lib/api/whatsappAlerts";

import { ALERTS_PAGE_READS, alertPreferencesFixture, pushStatusFixture } from "./fixtures/alertPreferences";
import { noContent, renderClientPage, type Routes } from "./harness";

/**
 * ALERTS YOU CAN SHAPE (D-1048): the table draws only the cells the server offers, an
 * always-on row has no box to untick, the account cells are read-only to anyone the server
 * says may not change them, and a save sends back exactly the cells left off.
 */

const ME = {
  user_id: "u1",
  realm: "client",
  role: "owner",
  permissions: ["org:read", "org:manage", "leads:read", "leads:write"],
  impersonating: false,
  organization: { id: "o1", name: "Sri Clinic", slug: "acme", status: "active" },
};

function routes(over: Routes = {}): Routes {
  return {
    "/v1/me": ME,
    [WHATSAPP_ALERTS_PATH]: {
      status: "none",
      channel: null,
      captured_at: null,
      notice_version: null,
      messageable: false,
      current_notice_version: "whatsapp-alerts-v1",
      current_notice_text: "I agree.",
      delivery_available: false,
      delivery_unavailable_reason: "Not ready.",
    },
    "/v1/team-alerts/contacts": { contacts: [], max_contacts: 10, whatsapp_accounts: [] },
    [DAILY_SUMMARY_PATH]: { enabled: false, slot: "evening", email_addresses: 1, whatsapp: false },
    ...ALERTS_PAGE_READS,
    ...over,
  };
}

describe("the alert table", () => {
  it("sends back the cells left off, and offers no box on an always-on row", async () => {
    const { calls } = await renderClientPage(
      <AlertsPage />,
      routes({ "PUT /v1/notifications/preferences": alertPreferencesFixture() }),
    );
    // The first row is the hot-lead row; its email box is the first "by Email".
    const [email] = await screen.findAllByRole("checkbox", { name: /by Email/ });
    expect(screen.queryByRole("checkbox", { name: /Low credit/ })).toBeNull();
    expect(screen.getAllByText("Always").length).toBeGreaterThan(0);
    fireEvent.click(email!);
    fireEvent.click(screen.getByRole("button", { name: /Save alerts/ }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    const put = calls.find((c) => c.method === "PUT");
    const body = JSON.parse(put?.body ?? "{}");
    expect(body.off).toEqual(["hot_lead:email"]);
    expect(body.daily_cap).toBe(12);
  });

  it("keeps the account cells read-only for someone who does not set them", async () => {
    await renderClientPage(
      <AlertsPage />,
      routes({
        "/v1/notifications/preferences": alertPreferencesFixture({
          governs_account: false,
          account_editable: false,
        }),
      }),
    );
    const boxes = await screen.findAllByRole("checkbox", { name: /by Email/ });
    expect(boxes.every((b) => (b as HTMLInputElement).disabled)).toBe(true);
    expect(screen.getByText(/set by the owner/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /sample WhatsApp/ })).toBeNull();
  });
});

/**
 * PHONE ALERTS (D-1054): off and said plainly without a signing key; on a browser that can,
 * the permission is asked from the tap and the subscription the browser returns is what the
 * server receives; a device already on offers pause and test.
 */
describe("phone alerts", () => {
  const KEY = "BP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A8";
  const DEVICE = {
    id: "d1",
    label: "Chrome on Android",
    paused_until: null,
    created_at: "2026-11-28T10:00:00Z",
    last_sent_at: null,
  };

  afterEach(() => {
    vi.unstubAllGlobals();
    window.localStorage.clear();
  });

  function pushCapableBrowser() {
    const subscription = {
      endpoint: "https://fcm.googleapis.com/fcm/send/abc",
      options: { applicationServerKey: null },
      toJSON: () => ({
        endpoint: "https://fcm.googleapis.com/fcm/send/abc",
        keys: { p256dh: KEY, auth: "BTBZMqHH6r4Tts7J_aSIgg" },
      }),
      unsubscribe: vi.fn(async () => true),
    };
    const registration = {
      pushManager: { getSubscription: vi.fn(async () => null), subscribe: vi.fn(async () => subscription) },
    };
    const requestPermission = vi.fn(async () => "granted");
    vi.stubGlobal("Notification", Object.assign(function Notification() {}, { permission: "default", requestPermission }));
    vi.stubGlobal("PushManager", function PushManager() {});
    Object.defineProperty(navigator, "serviceWorker", {
      configurable: true,
      value: {
        register: vi.fn(async () => registration),
        ready: Promise.resolve(registration),
        getRegistration: vi.fn(async () => registration),
      },
    });
    return { requestPermission, registration, subscription };
  }

  async function turnOffThisDevice() {
    const browser = pushCapableBrowser();
    browser.registration.pushManager.getSubscription.mockResolvedValue(browser.subscription as never);
    window.localStorage.setItem("calevate.phoneDevice.acme", "d1");
    const { calls } = await renderClientPage(
      <AlertsPage />,
      routes({
        "/v1/notifications/push": pushStatusFixture({ available: true, public_key: KEY, devices: [DEVICE] }),
        "DELETE /v1/notifications/push/devices/d1": noContent(),
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: /Turn off/ }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE")).toBe(true));
    return browser;
  }

  it("says plainly that phone alerts are not switched on yet", async () => {
    await renderClientPage(<AlertsPage />, routes());
    expect(await screen.findByText(/Not switched on yet/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Turn on phone alerts/ })).toBeNull();
    expect(screen.getAllByRole("columnheader", { name: "Phone" }).length).toBe(1);
  });

  it("asks from the tap and sends the browser's subscription", async () => {
    const browser = pushCapableBrowser();
    const { calls } = await renderClientPage(
      <AlertsPage />,
      routes({
        "/v1/notifications/push": pushStatusFixture({ available: true, public_key: KEY }),
        "PUT /v1/notifications/push/devices": DEVICE,
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: /Turn on phone alerts/ }));
    expect(browser.requestPermission).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(calls.some((c) => c.method === "PUT" && c.path.includes("/push/devices"))).toBe(true));
    const put = calls.find((c) => c.method === "PUT" && c.path.includes("/push/devices"));
    const body = JSON.parse(put?.body ?? "{}");
    expect(body.endpoint).toBe("https://fcm.googleapis.com/fcm/send/abc");
    expect(body.keys).toEqual({ p256dh: KEY, auth: "BTBZMqHH6r4Tts7J_aSIgg" });
    expect(browser.registration.pushManager.subscribe).toHaveBeenCalledWith(
      expect.objectContaining({ userVisibleOnly: true }),
    );
    expect(window.localStorage.getItem("calevate.phoneDevice.acme")).toBe("d1");
  });

  it("drops the browser's subscription when this device is turned off", async () => {
    const browser = await turnOffThisDevice();
    expect(browser.subscription.unsubscribe).toHaveBeenCalledTimes(1);
    expect(window.localStorage.getItem("calevate.phoneDevice.acme")).toBeNull();
  });

  it("keeps the browser's subscription while another business on it still has alerts on", async () => {
    // One browser has one push subscription; both businesses' devices point at it.
    window.localStorage.setItem("calevate.phoneDevice.other-business", "d9");
    const browser = await turnOffThisDevice();
    expect(browser.subscription.unsubscribe).not.toHaveBeenCalled();
    expect(window.localStorage.getItem("calevate.phoneDevice.acme")).toBeNull();
    expect(window.localStorage.getItem("calevate.phoneDevice.other-business")).toBe("d9");
  });

  it("pauses this device for the rest of today", async () => {
    pushCapableBrowser();
    window.localStorage.setItem("calevate.phoneDevice.acme", "d1");
    const { calls } = await renderClientPage(
      <AlertsPage />,
      routes({
        "/v1/notifications/push": pushStatusFixture({ available: true, public_key: KEY, devices: [DEVICE] }),
        "PATCH /v1/notifications/push/devices/d1": { ...DEVICE, paused_until: "2026-11-28T18:30:00Z" },
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: /Pause for today/ }));
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true));
    expect(JSON.parse(calls.find((c) => c.method === "PATCH")?.body ?? "{}")).toEqual({ pause: "today" });
    expect(screen.getByRole("button", { name: /Send a test/ })).toBeTruthy();
  });
});

