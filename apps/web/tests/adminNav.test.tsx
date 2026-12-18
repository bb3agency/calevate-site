import { act, fireEvent, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ADMIN_ME_PATH, type AdminMe } from "@/app/admin/access";
import { AdminCommandPalette } from "@/app/admin/AdminCommandPalette";
import { ADMIN_NAV } from "@/app/admin/adminNav";
import AdminLayout from "@/app/admin/layout";
import { HOLDS_PATH } from "@/lib/api/holds";
import { OPEN_CALL_LINE_REQUESTS_PATH } from "@/lib/api/callLines";
import { KYC_REVIEWS_PATH } from "@/lib/api/kycReview";

import { renderAdminPage } from "./harness";

let pathname = "/admin";
vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => pathname,
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn(), back: vi.fn(), prefetch: vi.fn() }),
}));

/**
 * Every admin screen, its name and the permission its routes ask for, whatever group it sits
 * in. Regrouping the sidebar must not touch this table; removing a row means the screen is gone.
 */
const SCREENS: [href: string, label: string, permission: string, hidden?: true][] = [
  ["/admin", "Clients", "admin:tenants"],
  ["/admin/health", "Client health", "org:read"],
  ["/admin/spend", "Money board", "billing:read"],
  ["/admin/payments", "Payments", "org:read"],
  ["/admin/holds", "Held accounts", "org:read"],
  ["/admin/kyc-reviews", "Identity reviews", "admin:tenants"],
  ["/admin/call-complaints", "Call complaints", "admin:tenants"],
  ["/admin/new-numbers", "New numbers", "admin:tenants"],
  ["/admin/calling-numbers", "Calling numbers", "org:read"],
  ["/admin/qa-sampling", "Call quality checks", "org:read"],
  ["/admin/announcements", "Announcements", "admin:tenants"],
  ["/admin/assistant", "Pip", "copilot:admin"],
  ["/admin/new", "New client", "admin:tenants"],
  ["/admin/ops", "Operations", "ops:manage"],
  ["/admin/ops/config", "Platform configuration", "platform:config", true],
  ["/admin/ops/voices", "Voices", "ops:manage"],
  ["/admin/ops/voice-comparison", "Voice comparison", "ops:manage", true],
  ["/admin/ops/spoken-style", "Spoken style", "ops:manage"],
  ["/admin/ops/call-words", "Call words", "ops:manage"],
  ["/admin/ops/call-lines", "Call lines", "ops:manage"],
  ["/admin/ops/maintenance", "Planned maintenance", "ops:manage"],
  ["/admin/ops/engine", "Switch engine", "platform:config"],
  ["/admin/ops/dnc", "Do-not-call list", "ops:manage"],
  ["/admin/ops/alerts", "Alerts", "ops:manage"],
  ["/admin/ops/healer", "Auto-healer", "ops:manage"],
  ["/admin/ops/reply-times", "Voice response time", "ops:manage"],
  ["/admin/ops/reply-speed", "Reply speed by language", "ops:manage"],
  ["/admin/ops/pip-quality", "Pip quality", "ops:manage"],
  ["/admin/ops/call-mistakes", "Call mistakes", "ops:manage"],
  ["/admin/ops/whatsapp", "Clients' WhatsApp", "admin:tenants"],
  ["/admin/operators", "Admin accounts", "admin:operators"],
];

const SUPERADMIN: AdminMe = {
  realm: "admin",
  user_id: "0192f0aa-7777-7000-8000-0000000000a1",
  role: "superadmin",
  permissions: [...new Set(SCREENS.map(([, , permission]) => permission))],
};

const ROUTES = {
  [ADMIN_ME_PATH]: SUPERADMIN,
  [HOLDS_PATH]: [],
  [OPEN_CALL_LINE_REQUESTS_PATH]: [],
  [KYC_REVIEWS_PATH]: [],
  "/v1/admin/tenants": { rows: [], total: 0, limit: 25, offset: 0 },
};

const byHref = (a: readonly unknown[], b: readonly unknown[]) => String(a[0]).localeCompare(String(b[0]));

async function renderShell(me: AdminMe = SUPERADMIN) {
  let result!: ReturnType<typeof renderAdminPage>;
  await act(async () => {
    result = renderAdminPage(
      <AdminLayout>
        <p>screen</p>
      </AdminLayout>,
      { ...ROUTES, [ADMIN_ME_PATH]: me },
    );
  });
  await screen.findByText(`${me.role} · all clients`);
  return result;
}

/** A group's links as a person can reach them: what sits in a closed group is inert. */
function reachable(name: string): string[] {
  const group = screen.getByRole("group", { name });
  return Array.from(group.querySelectorAll("a"))
    .filter((link) => link.closest("[inert]") === null)
    .map((link) => link.textContent ?? "");
}

const heading = (name: string) => screen.queryByRole("button", { name });

beforeEach(() => {
  pathname = "/admin";
  window.localStorage.clear();
});

describe("the admin sidebar's groups", () => {
  it("hold every screen once, with its own name and permission", () => {
    const listed = ADMIN_NAV.flatMap((group) => group.items).map((item) =>
      item.hideUnlessAllowed
        ? [item.href, item.label, item.permission, true]
        : [item.href, item.label, item.permission],
    );
    expect(listed.sort(byHref)).toEqual([...SCREENS].sort(byHref));
  });

  it("link to every screen from the sidebar", async () => {
    const { container } = await renderShell();
    const nav = container.querySelector("nav.custom-scrollbar");
    const hrefs = Array.from(nav?.querySelectorAll("a") ?? []).map((a) => a.getAttribute("href"));
    expect(hrefs.sort()).toEqual(SCREENS.map(([href]) => href).sort());
  });

  it("offer every screen in the command palette", async () => {
    await act(async () => {
      renderAdminPage(<AdminCommandPalette />, ROUTES);
    });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Search clients and pages" })));
    const pages = within(await screen.findByRole("group", { name: "Pages" }));
    await pages.findByRole("option", { name: /Platform configuration/ });
    expect(pages.getAllByRole("option")).toHaveLength(SCREENS.length);
    for (const [, label] of SCREENS) {
      expect(pages.getAllByRole("option").some((row) => row.textContent?.startsWith(label)), label).toBe(true);
    }
  });

  it("fold the rare groups and open them from their heading", async () => {
    await renderShell();
    expect(reachable("Running the platform")).toContain("Operations");
    expect(reachable("How agents speak")).toEqual([]);

    const button = heading("How agents speak");
    expect(button?.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(button!);
    expect(heading("How agents speak")?.getAttribute("aria-expanded")).toBe("true");
    expect(reachable("How agents speak")).toContain("Voices");
  });

  it("start folded where this account may use nothing, with the reasons one press away", async () => {
    await renderShell({ ...SUPERADMIN, role: "operator", permissions: ["admin:tenants", "org:read"] });
    const platform = screen.getByRole("group", { name: "Running the platform" });
    expect(platform.querySelector("[inert]")).not.toBeNull();
    fireEvent.click(heading("Running the platform")!);
    expect(platform.querySelector("[inert]")).toBeNull();
    expect(platform.textContent).toContain("open the operations console. Ask a superadmin.");
  });

  it("remember what was opened and what was closed", async () => {
    const first = await renderShell();
    fireEvent.click(heading("Set-up and team")!);
    fireEvent.click(heading("Running the platform")!);
    first.unmount();

    await renderShell();
    expect(reachable("Set-up and team")).toContain("Admin accounts");
    expect(reachable("Running the platform")).toEqual([]);
  });

  it("still fold when the browser refuses storage", async () => {
    const refuse = () => {
      throw new Error("storage refused");
    };
    const get = vi.spyOn(Storage.prototype, "getItem").mockImplementation(refuse);
    const set = vi.spyOn(Storage.prototype, "setItem").mockImplementation(refuse);
    try {
      await renderShell();
      fireEvent.click(heading("Calls and quality")!);
      expect(reachable("Calls and quality")).toContain("Call mistakes");
    } finally {
      get.mockRestore();
      set.mockRestore();
    }
  });

  it("keep the current page's group open, with nothing to fold it away", async () => {
    pathname = "/admin/ops/call-words";
    await renderShell();
    expect(reachable("How agents speak")).toContain("Call words");
    expect(heading("How agents speak")).toBeNull();
  });

  it("show every screen on the collapsed rail, which has no headings to press", async () => {
    await renderShell();
    fireEvent.click(screen.getByRole("button", { name: "Collapse sidebar" }));
    expect(reachable("How agents speak")).toContain("Voices");
    expect(heading("How agents speak")).toBeNull();
  });
});
