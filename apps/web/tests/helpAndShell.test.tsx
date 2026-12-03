import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { businessItems } from "@/app/c/[slug]/BusinessSwitch";
import { formatINR } from "@/components/ui";
import DataRightsPage from "@/app/c/[slug]/data-rights/page";
import HelpIndexPage from "@/app/c/[slug]/help/page";
import HelpTopicPage from "@/app/c/[slug]/help/[topic]/page";
import { phoneTabActive } from "@/app/c/[slug]/PhoneBar";
import { ACCOUNT_TOUR_STEPS, accountTourIdOf } from "@/lib/accountTour";
import type { Me } from "@/lib/api/client";
import { liveRatePhrase } from "@/lib/api/liveRate";
import { whatsAppHref } from "@/lib/api/helpContact";
import { clientNavigation } from "@/lib/clientNav";
import { clientPageTitle } from "@/lib/clientPageTitle";
import { HELP_PAGES } from "@/lib/helpPages";
import { jobStarters } from "@/lib/jobStarters";
import { talkShare } from "@/lib/talkShare";

import { expectNoA11yViolations } from "./a11y";
import { renderClientPage } from "./harness";

/**
 * Lane C6: Help (W12.3), the account tour (W12.4), the phone bar (W12.5), switching
 * business (W12.6), the job cards (W12.2), money while calls run (W9.3), who talked more
 * (W8.4) and what agents remember (W7.3).
 */

const OWNER: Me = {
  impersonating: false,
  withheld_acts: [],
  permissions: ["calls:read", "calls:read_raw", "leads:read", "org:read", "org:manage"],
  realm: "client",
  role: "owner",
  user_id: "user_1",
  organization: null,
};

function indexParams(): Promise<{ slug: string }> {
  return Promise.resolve({ slug: "acme" });
}

function topicParams(topic: string): Promise<{ slug: string; topic: string }> {
  return Promise.resolve({ slug: "acme", topic });
}

describe("help pages", () => {
  it("are eight, each dated and each sending the owner to a screen the console has", () => {
    expect(HELP_PAGES).toHaveLength(8);
    const paths = new Set(clientNavigation("acme").flatMap((g) => g.items.map((i) => i.href)));
    for (const page of HELP_PAGES) {
      expect(page.updated).toMatch(/^\d{1,2} [A-Z][a-z]{2} \d{4}$/);
      expect(paths.has(`/c/acme${page.next.path.split("?")[0]}`)).toBe(true);
    }
  });

  it("name no provider", () => {
    const text = JSON.stringify(HELP_PAGES).toLowerCase();
    for (const vendor of ["thinnest", "cartesia", "gemini", "sarvam", "cashfree", "azure"]) {
      expect(text).not.toContain(vendor);
    }
  });

  it("are titled in the header", () => {
    expect(clientPageTitle("acme", "/c/acme/help/credits")).toBe("How Calevate works");
  });

  it("offer no way to a person until the support contact is set", async () => {
    await renderClientPage(<HelpIndexPage params={indexParams()} />, { "/v1/me": OWNER });
    await screen.findByRole("button", { name: /Show me around/ });
    expect(screen.queryByRole("link", { name: /WhatsApp/ })).toBeNull();
  });

  it("offer WhatsApp and a call, with the hours, once it is", async () => {
    await renderClientPage(<HelpIndexPage params={indexParams()} />, {
      "/v1/me": OWNER,
      "/v1/help/contact": { available: true, phone: "+919000012345", hours: "Mon-Sat, 10am-6pm IST" },
    });
    const chat = await screen.findByRole("link", { name: /Talk to us on WhatsApp/ });
    expect(chat.getAttribute("href")).toBe("https://wa.me/919000012345");
    expect(screen.getByRole("link", { name: /Call us/ }).getAttribute("href")).toBe("tel:+919000012345");
    expect(screen.getByText(/Mon-Sat, 10am-6pm IST/)).toBeTruthy();
    expect(whatsAppHref("+911234")).toBe("https://wa.me/911234");
  });

  it("shows one page with its date", async () => {
    const { container } = await renderClientPage(<HelpTopicPage params={topicParams("credits")} />, {
      "/v1/me": OWNER,
    });
    await screen.findByText(/Updated 28 Nov 2026/);
    await expectNoA11yViolations(container, "a help page");
  });

  it("opens the tour only when asked", async () => {
    await renderClientPage(<HelpIndexPage params={indexParams()} />, { "/v1/me": OWNER });
    const start = await screen.findByRole("button", { name: /Show me around/ });
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(start);
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("Step 1 of 4")).toBeTruthy();
  });
});

describe("the account tour", () => {
  it("is four steps over Dashboard, Agents, Leads and Credits", () => {
    expect(ACCOUNT_TOUR_STEPS.map((s) => s.id)).toEqual(["dashboard", "agents", "leads", "credits"]);
    expect(accountTourIdOf("")).toBe("dashboard");
    expect(accountTourIdOf("/billing")).toBe("credits");
    expect(accountTourIdOf("/calls")).toBeUndefined();
  });
});

describe("the phone bar", () => {
  it("lights Home only on the dashboard and a tab on its own screens", () => {
    expect(phoneTabActive("/c/acme", "acme", "")).toBe(true);
    expect(phoneTabActive("/c/acme/leads", "acme", "")).toBe(false);
    expect(phoneTabActive("/c/acme/leads/42", "acme", "/leads")).toBe(true);
  });
});

describe("switching business", () => {
  it("lists every business and holds the open one still", () => {
    const opened: string[] = [];
    const items = businessItems(
      [
        { slug: "acme", name: "Acme", role: "owner" },
        { slug: "bhavani", name: "Bhavani Seeds", role: "staff" },
      ],
      "acme",
      (slug) => opened.push(slug),
    );
    expect(items.map((i) => [i.label, i.hint, i.disabled])).toEqual([
      ["Acme", "Open now", true],
      ["Bhavani Seeds", "Team", false],
    ]);
    items[1].onSelect?.();
    expect(opened).toEqual(["bhavani"]);
  });
});

describe("job cards", () => {
  it("are six, in this business's words where its copy has them", () => {
    expect(jobStarters(null)).toHaveLength(6);
    const own = jobStarters({ outbound_purpose: "Call farmers who asked about seeds." });
    expect(own.find((s) => s.key === "call_new_leads")?.line).toBe("Call farmers who asked about seeds.");
  });
});

describe("money and talk on calls", () => {
  it("says the live rate only when the server priced it", () => {
    expect(liveRatePhrase({ calls: 2, inr_per_min: "10.50" })).toBe(`about ${formatINR("10.50")} a minute`);
    expect(liveRatePhrase({ calls: 2, inr_per_min: null })).toBeNull();
    expect(liveRatePhrase(undefined)).toBeNull();
  });

  it("shares who talked more by words said", () => {
    expect(talkShare([])).toBeNull();
    expect(
      talkShare([
        { speaker: "agent", text: "one two three" },
        { speaker: "caller", text: "four" },
      ]),
    ).toEqual({ agent: 75, caller: 25 });
  });
});

describe("what your agents remember", () => {
  const CALLER = {
    call_id: "0192f0aa-5555-7000-8000-0000000000c1",
    last4: "4321",
    lead_name: null,
    agent_name: "Anjali",
    calls: 3,
    last_call_at: "2026-11-27T06:00:00Z",
    last_outcome: "answered",
  };
  const LISTED = {
    memory_on: true,
    callers: [CALLER],
    more: false,
    limit: 200,
    engine_memory_clearable: false,
  };
  const base = {
    "/v1/me": OWNER,
    "/v1/compliance/deletion-requests?limit=100": [],
    "/v1/compliance/rights-requests?limit=100": {
      items: [],
      open: 0,
      due_soon: 0,
      overdue: 0,
      response_days: 90,
      reminder_days: 14,
    },
  };

  it("lists callers by their last four digits", async () => {
    await renderClientPage(<DataRightsPage />, { ...base, "/v1/compliance/remembered-callers": LISTED });
    await screen.findByText("Caller ending 4321");
    expect(screen.getByText(/Anjali · 3 calls/)).toBeTruthy();
  });

  it("forgets through the erasure path after a confirmation that names the engine's limit", async () => {
    const { calls } = await renderClientPage(<DataRightsPage />, {
      ...base,
      "/v1/compliance/remembered-callers": LISTED,
      [`POST /v1/compliance/remembered-callers/${CALLER.call_id}/forget`]: {
        request_id: "0192f0aa-6666-7000-8000-0000000000d1",
        status: "pending",
        already_open: false,
        engine_memory_cleared: false,
      },
    });
    fireEvent.click(await screen.findByRole("button", { name: "Forget" }));
    const dialog = await screen.findByRole("dialog", { name: /Forget Caller ending 4321/ });
    expect(within(dialog).getByText(/may stay until we can clear it/)).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Forget this caller" }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === "POST" && c.path.endsWith(`${CALLER.call_id}/forget`))).toBe(true),
    );
  });

  it("promises nothing is left behind where the memory is our own call records", async () => {
    await renderClientPage(<DataRightsPage />, {
      ...base,
      "/v1/compliance/remembered-callers": { ...LISTED, engine_memory_clearable: true },
    });
    fireEvent.click(await screen.findByRole("button", { name: "Forget" }));
    const dialog = await screen.findByRole("dialog", { name: /Forget Caller ending 4321/ });
    expect(within(dialog).queryByText(/may stay until we can clear it/)).toBeNull();
  });

  it("says memory is off with nobody listed", async () => {
    await renderClientPage(<DataRightsPage />, base);
    await screen.findByText("Memory is off. Every call starts fresh.");
  });
});
