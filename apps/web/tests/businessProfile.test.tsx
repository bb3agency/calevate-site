import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { SetupWizard } from "@/app/c/[slug]/settings/business/SetupWizard";
import { SetupChecklist } from "@/app/c/[slug]/SetupChecklist";
import { BusinessProfileScreen } from "@/app/c/[slug]/settings/business/BusinessProfileScreen";
import {
  draftFromProfile,
  rebaseDraft,
  stepCopy,
  toPatch,
  type BusinessProfile,
} from "@/lib/api/businessProfile";

import { NEUTRAL_WORDING } from "./businessProfileFixture";
import { renderClientPage } from "./harness";

/**
 * The client's business profile (D-695): the setup wizard, the Business profile screen
 * and the wire mapping between them. What matters is that a step saves only its own topic,
 * that "closed" and "not answered" stay different answers, that prices stay the digits
 * typed, and that every step can be skipped.
 */

const OWNER = {
  realm: "client",
  user_id: "u1",
  tenant_id: "t1",
  org_slug: "acme",
  role: "owner",
  permissions: ["org:read", "org:manage", "agents:read"],
  impersonating: false,
  withheld_acts: [],
};

const STEPS = ["hours", "branches", "services", "faqs", "staff", "booking", "contacts", "languages"] as const;

function profile(over: Partial<BusinessProfile> = {}): BusinessProfile {
  return {
    business_name: "Sunrise Dental",
    legal_name: null,
    wording: NEUTRAL_WORDING,
    hours: [
      { day: "mon", opens: "09:30", closes: "18:00", closed: false },
      { day: "sun", opens: null, closes: null, closed: true },
    ],
    branches: [{ label: "Main", address: "12 MG Road, Hyderabad" }],
    services: [{ name: "Root canal", price_inr: "8000", notes: null }],
    faqs: [],
    staff: [],
    booking_rules: null,
    facts: [],
    fact_slots: [],
    contacts: [{ id: "c1", label: "Reception", phone_e164: "+919000000123", note: null }],
    languages: ["te-IN"],
    setup: {
      steps: STEPS.map((id) => ({ id, state: "todo" as const })),
      started: true,
      dismissed: false,
      complete: false,
      on_dashboard: true,
      nudges: [],
    },
    blockers: [],
    required_steps: ["hours", "branches", "services", "contacts"],
    updated_at: null,
    agents_updated: null,
    ...over,
  };
}

describe("the wire mapping", () => {
  it("sends a contact's mobile as E.164 however it was typed (journey audit E10)", () => {
    const telugu = [..."9876543210"].map((d) => String.fromCodePoint(0x0c66 + Number(d))).join("");
    const draft = draftFromProfile(profile());
    for (const typed of ["98765 43210", telugu]) {
      const contacts = [{ ...draft.escalation_contacts[0], phone_e164: typed }];
      const patch = toPatch({ ...draft, escalation_contacts: contacts }, "contacts");
      expect(patch.contacts?.[0]?.phone_e164).toBe("+919876543210");
    }
  });

  it("brings untouched steps up to a newer profile and keeps the edited ones", () => {
    // The wizard left open while a contact is added elsewhere: saving the untouched Contacts
    // step from the first copy deleted that contact.
    const first = draftFromProfile(profile());
    const typing = { ...first, booking_rules: "Call to book." };
    const newer = draftFromProfile(
      profile({
        booking_rules: "Book on WhatsApp.",
        contacts: [
          { id: "c1", label: "Reception", phone_e164: "+919000000123", note: null },
          { id: "c2", label: "Owner", phone_e164: "+919000000124", note: null },
        ],
      }),
    );
    const rebased = rebaseDraft(typing, first, newer);
    expect(toPatch(rebased, "contacts").contacts?.map((c) => c.id)).toEqual(["c1", "c2"]);
    expect(rebased.booking_rules).toBe("Call to book.");
  });

  it("keeps closed apart from not answered", () => {
    const draft = draftFromProfile(profile());
    const tue = draft.business_hours.find((day) => day.day === "tue");
    const sun = draft.business_hours.find((day) => day.day === "sun");
    expect(tue).toMatchObject({ opens: "", closes: "", closed: false });
    expect(sun?.closed).toBe(true);
    const patch = toPatch(draft, "hours");
    expect(patch.hours?.map((day) => day.day)).toEqual(["mon", "sun"]);
  });

  it("sends only the topic of the step being saved", () => {
    const draft = draftFromProfile(profile());
    expect(Object.keys(toPatch(draft, "services"))).toEqual(["services"]);
    expect(Object.keys(toPatch(draft, "contacts"))).toEqual(["contacts"]);
  });

  it("sends a price as the digits typed and keeps a contact's identity", () => {
    const draft = draftFromProfile(profile());
    draft.services[0].price_inr = "1500.50";
    expect(toPatch(draft, "services").services?.[0].price_inr).toBe("1500.50");
    expect(toPatch(draft, "contacts").contacts?.[0].id).toBe("c1");
  });

  it("drops rows nobody typed in", () => {
    const draft = draftFromProfile(profile());
    draft.faqs.push({ question: "", answer: "" });
    expect(toPatch(draft, "faqs").faqs).toEqual([]);
  });

  it("asks the business type's facts and keeps the owner's own beside them", () => {
    const draft = draftFromProfile(
      profile({
        fact_slots: [
          { key: "delivery_areas", label: "Delivery areas", hint: "Where you deliver." },
          { key: "returns", label: "Returns and exchanges", hint: "Whether you take things back." },
        ],
        facts: [
          { slot: "delivery_areas", label: "Delivery areas", value: "Within 5 km" },
          { slot: null, label: "App link", value: "Search our name in the app store" },
        ],
      }),
    );
    expect(draft.facts.map((row) => [row.label, row.value, row.fixed])).toEqual([
      ["Delivery areas", "Within 5 km", true],
      ["Returns and exchanges", "", true],
      ["App link", "Search our name in the app store", false],
    ]);
    // An unanswered slot is not sent; only the facts section is.
    const patch = toPatch(draft, "facts");
    expect(Object.keys(patch)).toEqual(["facts"]);
    expect(patch.facts).toEqual([
      { slot: "delivery_areas", label: "Delivery areas", value: "Within 5 km" },
      { slot: null, label: "App link", value: "Search our name in the app store" },
    ]);
  });

  it("keeps a fact whose slot the business type no longer asks for", () => {
    const draft = draftFromProfile(
      profile({ facts: [{ slot: "batches", label: "Batch timings", value: "6 to 8 pm" }] }),
    );
    expect(draft.facts).toEqual([
      { slot: "batches", label: "Batch timings", value: "6 to 8 pm", fixed: false, hint: "" },
    ]);
  });

  it("says the languages are where new agents start, not a change to existing ones (D-815)", () => {
    const hint = stepCopy("languages").hint;
    expect(hint).toContain("New agents start out replying in these");
    expect(hint).toContain("Agents you already have keep theirs");
  });
});

describe("the setup wizard", () => {
  it("asks one topic at a time and lets a step be skipped", async () => {
    const { calls } = await renderClientPage(<SetupWizard />, {
      "/v1/me": OWNER,
      "/v1/business-profile": profile(),
      "/v1/business-profile/setup": profile(),
    });
    await screen.findByRole("heading", { name: "When are you open?" });
    fireEvent.click(await screen.findByRole("button", { name: /Skip/ }));
    await waitFor(() => {
      const skip = calls.find((call) => call.method === "POST" && call.path === "/v1/business-profile/setup");
      expect(skip).toBeTruthy();
      expect(JSON.parse(skip?.body ?? "{}")).toEqual({ action: "skip", step: "hours" });
    });
    await screen.findByRole("heading", { name: "Where are you?" });
  });

  it("saves only the step's own topic and moves on", async () => {
    const { calls } = await renderClientPage(<SetupWizard />, {
      "/v1/me": OWNER,
      "/v1/business-profile": profile(),
      "PATCH /v1/business-profile": profile(),
    });
    await screen.findByRole("heading", { name: "When are you open?" });
    const save = screen.getByRole("button", { name: "Save and continue" });
    await waitFor(() => expect((save as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(save);
    await waitFor(() => {
      const patch = calls.find((call) => call.method === "PATCH");
      expect(patch).toBeTruthy();
      expect(Object.keys(JSON.parse(patch?.body ?? "{}"))).toEqual(["hours"]);
    });
    await screen.findByRole("heading", { name: "Where are you?" });
  });

  it("lets go of the unsaved-changes guard once a step saves, though the server tidied it", async () => {
    window.history.replaceState(null, "", "/c/acme/settings/business/setup?step=services");
    const { calls } = await renderClientPage(<SetupWizard />, {
      "/v1/me": OWNER,
      "/v1/business-profile": profile(),
      // Stored trimmed, as the server stores every name.
      "PATCH /v1/business-profile": profile({ services: [{ name: "Scaling", price_inr: "8000", notes: null }] }),
    });
    await screen.findByRole("heading", { name: "What do you offer?" });
    const name = document.getElementById("profile-services-0-name") as HTMLInputElement;
    fireEvent.change(name, { target: { value: "Scaling " } });
    fireEvent.click(screen.getByRole("button", { name: "Save and continue" }));
    await waitFor(() => expect(calls.some((call) => call.method === "PATCH")).toBe(true));
    await screen.findByRole("heading", { name: "What do callers often ask?" });
    const leaving = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(leaving);
    expect(leaving.defaultPrevented).toBe(false);
  });

  it("refuses a day with only one time before anything is sent", async () => {
    const { calls } = await renderClientPage(<SetupWizard />, {
      "/v1/me": OWNER,
      "/v1/business-profile": profile({ hours: [] }),
    });
    await screen.findByRole("heading", { name: "When are you open?" });
    const opens = document.getElementById("profile-business_hours-tue-opens") as HTMLInputElement;
    fireEvent.change(opens, { target: { value: "09:00" } });
    expect(await screen.findAllByText(/Give both times, or tick Closed/)).not.toHaveLength(0);
    expect(calls.some((call) => call.method === "PATCH")).toBe(false);
  });

  it("marks the steps the server says an agent needs before it takes calls (D-838)", async () => {
    await renderClientPage(<SetupWizard />, {
      "/v1/me": OWNER,
      // No agent answers calls or hands them over, so people who take calls are not needed.
      "/v1/business-profile": profile({ required_steps: ["hours", "branches", "services"] }),
    });
    await screen.findByRole("heading", { name: "When are you open?" });
    expect(screen.getByText("Needed for calls")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /People who take calls/ }));
    await screen.findByRole("heading", { name: "Who can take a call?" });
    expect(screen.queryByText("Needed for calls")).toBeNull();
  });
});

describe("the business profile screen", () => {
  it("lists each missing fact once, linked to the step that fixes it", async () => {
    // E2E audit OB-25: the blockers were listed twice, in "Finish your business profile"
    // and again in "Your setup". The setup list carries them, marked as needed for calls.
    const { container } = await renderClientPage(<BusinessProfileScreen />, {
      "/v1/me": OWNER,
      "/v1/business-profile": profile({
        blockers: [
          { code: "service_missing", step: "services", message: "Add at least one thing you offer." },
        ],
      }),
    });
    const detail = await screen.findByText("Add at least one thing you offer.");
    expect(screen.queryByText("Finish your business profile")).toBeNull();
    expect(screen.getAllByText("Add at least one thing you offer.")).toHaveLength(1);
    const row = detail.closest("li") as HTMLElement;
    const link = within(row).getByRole("link", { name: /Open/ });
    expect(link.getAttribute("href")).toContain("/c/acme/settings/business?mode=steps&step=services");
    expect(container.textContent).toContain("Sunrise Dental");
  });

  it("keeps what is being typed in one section while another section's save lands", async () => {
    const { container } = await renderClientPage(<BusinessProfileScreen />, {
      "/v1/me": OWNER,
      "/v1/business-profile": profile(),
      "PATCH /v1/business-profile": profile({
        branches: [{ label: "Main", address: "14 MG Road, Hyderabad" }],
      }),
    });
    await screen.findAllByRole("button", { name: "Save" });
    const textboxesOf = (index: number) =>
      within(container.querySelectorAll("form")[index] as HTMLElement).getAllByRole("textbox");
    const address = textboxesOf(1).find(
      (box) => (box as HTMLInputElement).value === "12 MG Road, Hyderabad",
    ) as HTMLInputElement;
    fireEvent.change(address, { target: { value: "14 MG Road, Hyderabad" } });
    fireEvent.submit(container.querySelectorAll("form")[1] as HTMLFormElement);
    // Before the save answers, the owner is already typing in another section.
    const other = textboxesOf(5)[0] as HTMLInputElement | HTMLTextAreaElement;
    fireEvent.change(other, { target: { value: "Walk-ins before noon only" } });
    await screen.findByText("Your agents use this now.");
    expect((textboxesOf(5)[0] as HTMLInputElement).value).toBe("Walk-ins before noon only");
  });

  it("shows the business type's facts under their own names, and saves only them", async () => {
    const { calls } = await renderClientPage(<BusinessProfileScreen />, {
      "/v1/me": OWNER,
      "/v1/business-profile": profile({
        fact_slots: [{ key: "batches", label: "Batch timings", hint: "When batches or classes run." }],
      }),
      "PATCH /v1/business-profile": profile({
        fact_slots: [{ key: "batches", label: "Batch timings", hint: "When batches or classes run." }],
        facts: [{ slot: "batches", label: "Batch timings", value: "Evenings, 6 to 8" }],
      }),
    });
    const box = await screen.findByLabelText("Batch timings");
    fireEvent.change(box, { target: { value: "Evenings, 6 to 8" } });
    const section = box.closest("form") as HTMLFormElement;
    fireEvent.submit(section);
    await waitFor(() => {
      const patch = calls.find((call) => call.method === "PATCH");
      expect(JSON.parse(patch?.body ?? "null")).toEqual({
        facts: [{ slot: "batches", label: "Batch timings", value: "Evenings, 6 to 8" }],
      });
    });
  });

  it("asks the same facts one at a time, where the dashboard's next steps resume", async () => {
    window.history.replaceState(null, "", "/c/acme/settings/business?mode=steps&step=hours");
    await renderClientPage(<BusinessProfileScreen />, {
      "/v1/me": OWNER,
      "/v1/business-profile": profile(),
    });
    expect(await screen.findByRole("heading", { name: "When are you open?" })).toBeTruthy();
    expect(screen.getByRole("radio", { name: "One at a time" }).getAttribute("aria-checked")).toBe("true");
    expect(screen.queryByText("Your business")).toBeNull();
  });

  it("is read-only for staff, with the reason on screen", async () => {
    await renderClientPage(<BusinessProfileScreen />, {
      "/v1/me": { ...OWNER, role: "staff", permissions: ["org:read", "agents:read"] },
      "/v1/business-profile": profile(),
    });
    await screen.findByText(/Only an account owner can change the business profile/);
    expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
  });
});

describe("the setup checklist on Business profile (founder, 22 Oct 2026)", () => {
  it("shows even when the dashboard does not", async () => {
    const off = profile({ setup: { ...profile().setup, dismissed: true, on_dashboard: false } });
    await renderClientPage(<SetupChecklist />, {
      "/v1/me": OWNER,
      "/v1/business-profile": off,
    });
    expect(await screen.findByText("Your setup")).toBeTruthy();
  });
});
