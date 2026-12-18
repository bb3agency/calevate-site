import { act, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { BusinessCopySection, NEEDS_DETAILS, REFRESH_REQUEST, lastRefreshed, notJudged } from "@/app/c/[slug]/settings/business/BusinessCopySection";
import { TeachBox, exampleSentences } from "@/app/c/[slug]/knowledge/TeachBox";
import {
  CapabilityReason,
  capabilityLine,
  costLine,
  lastRunLine,
  learningLine,
  writtenLine,
} from "@/app/admin/tenants/[tenantId]/BusinessCopyPanel";
import type { AdminBusinessCopy, BusinessCopy, GeneratedPlaceholders } from "@/lib/api/businessCopy";
import { useClientSession } from "@/lib/api/session";
import { useAssistantRequests, type AssistantRequest } from "@/lib/copilot/launcher";
import { sameLanguage, useBusinessSuggestions, useVerticalExamples } from "@/lib/useVerticalExamples";
import { withGeneratedCopy } from "@/lib/verticalExamples";

import { examplesOf } from "./businessTypesFixture";
import { OWNER_ME } from "./fixtures/sharedReads";
import { NO_BUSINESS_COPY, renderClientPage } from "./harness";

/**
 * D-827: the account's own AI-written examples are laid over the per-trade table, which
 * stays the fallback until the first copy lands; the Business profile screen says when they
 * were last written and asks Pip for a refresh.
 */

const PLACEHOLDERS: GeneratedPlaceholders = {
  knowledge_title: "This week's oil prices",
  knowledge_answer: "Free home delivery above 500 rupees.",
  extraction_reason: "so we can pack the order before the customer arrives",
  script_brief: "We sell cold-pressed oils in Hyderabad.",
  extraction_label: "Oil wanted",
  extraction_options: "Pickup, Home delivery",
  end_call_rules: "Never promise stock.\nAlways offer a call back.",
  lead_search: "groundnut oil for Saturday",
  booking_job_title: "Take orders",
  booking_job_line: "Your agent can check your calendar and book pickup times.",
};

const LANDED: BusinessCopy = {
  ...NO_BUSINESS_COPY,
  placeholders: PLACEHOLDERS,
  steps: [{ name: "Take the order", example_line: "Enni litres kavali andi?" }],
  caller_details: ["Oil wanted", "Delivery area", "Quantity"],
  example_questions: ["Is the oil cold-pressed?", "Do you deliver on Sundays?", "Can I pay on delivery?"],
  language: "te-IN",
  generated_at: "2026-10-19T04:30:00Z",
};

describe("the generated copy is laid over the per-trade table", () => {
  it("keeps the table when nothing has landed", () => {
    expect(withGeneratedCopy(examplesOf("clinic"), null)).toEqual(examplesOf("clinic"));
  });

  it("replaces every generated key and keeps the two shown before an account exists", () => {
    const merged = withGeneratedCopy(examplesOf("clinic"), PLACEHOLDERS);
    expect(merged.knowledgeTitle).toBe("This week's oil prices");
    expect(merged.bookingJobTitle).toBe("Take orders");
    expect(merged.endCallRules).toBe("Never promise stock.\nAlways offer a call back.");
    expect(merged.orgName).toBe(examplesOf("clinic").orgName);
  });

  it("falls back key by key on a blank value", () => {
    const merged = withGeneratedCopy(examplesOf("retail"), { ...PLACEHOLDERS, lead_search: "  " });
    expect(merged.leadSearch).toBe(examplesOf("retail").leadSearch);
  });

  it("matches a language whatever the region", () => {
    expect(sameLanguage("te-IN", "te")).toBe(true);
    expect(sameLanguage("te-IN", "hi-IN")).toBe(false);
    expect(sameLanguage(null, null)).toBe(false);
  });
});

function Probe() {
  const eg = useVerticalExamples();
  const ideas = useBusinessSuggestions();
  useClientSession();
  return (
    <p>
      <span data-testid="service">{eg.knowledgeTitle}</span>
      <span data-testid="question">{ideas.exampleQuestions[0] ?? "none"}</span>
    </p>
  );
}

describe("useVerticalExamples reads the stored copy", () => {
  it("shows neutral examples, never its business type's, until the first copy lands", async () => {
    await renderClientPage(<Probe />, {
      "/v1/me": { ...OWNER_ME, organization: { ...OWNER_ME.organization, vertical_template: "retail" } },
    });
    // G2-1: an app filed as a shop read a grocery's examples until its copy landed.
    expect((await screen.findByTestId("service")).textContent).toBe(examplesOf(undefined).knowledgeTitle);
    expect(screen.getByTestId("service").textContent).not.toBe(examplesOf("retail").knowledgeTitle);
    expect(screen.getByTestId("question").textContent).toBe("none");
  });

  it("shows the account's own examples once they land", async () => {
    await renderClientPage(<Probe />, { "/v1/me": OWNER_ME, "/v1/business-copy": LANDED });
    expect((await screen.findByText("This week's oil prices")).textContent).toBeTruthy();
    expect(screen.getByTestId("question").textContent).toBe("Is the oil cold-pressed?");
  });
});

describe("the teach box's example is the account's own", () => {
  const teachBox = () => screen.getByRole("textbox", { name: "What should your agents know?" });
  const TEACH_READS = { "/v1/me": OWNER_ME, "/v1/kb/teach/open": { teaching: null } };

  const realEstate: BusinessCopy = {
    ...LANDED,
    placeholders: {
      ...PLACEHOLDERS,
      teach_note: "Villa plots in Shadnagar start at 45 lakh. Site visits on weekends. Never promise a loan.",
    },
  };

  it("offers the business's own example as sentences to tap, each written into the box", async () => {
    await renderClientPage(<TeachBox allowed reason={null} />, { ...TEACH_READS, "/v1/business-copy": realEstate });
    const examples = await screen.findByRole("list", { name: "Tap an example to start" });
    expect(Array.from(examples.querySelectorAll("button")).map((b) => b.textContent)).toEqual([
      "Villa plots in Shadnagar start at 45 lakh.",
      "Site visits on weekends.",
      "Never promise a loan.",
    ]);
    fireEvent.click(screen.getByRole("button", { name: "Villa plots in Shadnagar start at 45 lakh." }));
    fireEvent.click(screen.getByRole("button", { name: "Never promise a loan." }));
    expect((teachBox() as HTMLTextAreaElement).value).toBe("Villa plots in Shadnagar start at 45 lakh. Never promise a loan.");
  });

  it("never puts the example in the box's placeholder, so nothing reads as already filled in", async () => {
    await renderClientPage(<TeachBox allowed reason={null} />, { ...TEACH_READS, "/v1/business-copy": realEstate });
    await screen.findByRole("textbox", { name: "What should your agents know?" });
    const placeholder = teachBox().getAttribute("placeholder") ?? "";
    expect(placeholder).not.toMatch(/Shadnagar|For example/);
    // The box's own hint is ours, in English: no script outside Latin.
    expect(placeholder).toMatch(/^[\x20-\x7E…]+$/);
  });

  it("offers sentence starters, never the sample price, before the business's own example exists", async () => {
    await renderClientPage(<TeachBox allowed reason={null} />, { ...TEACH_READS, "/v1/business-copy": LANDED });
    const examples = await screen.findByRole("list", { name: "Start with" });
    const shown = examples.textContent ?? "";
    expect(shown).not.toContain(examplesOf(null).teachNote.split(".")[0]);
    expect(shown).not.toMatch(/₹|chilli/i);
    fireEvent.click(screen.getByRole("button", { name: "Our prices:" }));
    expect((teachBox() as HTMLTextAreaElement).value).toBe("Our prices: ");
  });

  it("names what happens next and labels the action by it", async () => {
    await renderClientPage(<TeachBox allowed reason={null} />, { ...TEACH_READS, "/v1/business-copy": LANDED });
    expect(await screen.findByRole("button", { name: "Teach this" })).toBeTruthy();
    expect(screen.getByText("Pip sorts it into facts. You check each before saving.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Let Pip/ })).toBeNull();
  });

  it("splits an example on Devanagari full stops too", () => {
    expect(exampleSentences("एक। दो। तीन। चार।")).toEqual(["एक।", "दो।", "तीन।"]);
    expect(exampleSentences(null)).toEqual([]);
  });

  it("is the same neutral example for every trade until the copy lands", () => {
    for (const vertical of ["clinic", "retail", "real_estate", "custom"]) {
      expect(examplesOf(vertical).teachNote).toBe(examplesOf(null).teachNote);
    }
  });
});

function listenToPip(): AssistantRequest[] {
  const asked: AssistantRequest[] = [];
  function Listener() {
    useAssistantRequests((request) => asked.push(request));
    return null;
  }
  render(<Listener />);
  return asked;
}

function Section({ canWrite = true }: { canWrite?: boolean }) {
  return <BusinessCopySection session={useClientSession()} canWrite={canWrite} />;
}

describe("the Business profile's examples row", () => {
  it("says when they were written and asks Pip for a refresh", async () => {
    const asked = listenToPip();
    const { calls } = await renderClientPage(<Section />, { "/v1/business-copy": LANDED });
    expect(await screen.findByText(lastRefreshed(LANDED, false, false))).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /^Refresh now: / }));
    });
    expect(asked.map((a) => a.prompt)).toEqual([REFRESH_REQUEST]);
    // The page asks Pip; it writes nothing itself.
    expect(calls.filter((c) => c.method !== "GET")).toEqual([]);
  });

  it("says the examples come from the business type before the first copy", async () => {
    await renderClientPage(<Section />, {});
    expect(await screen.findByText(/Not yet/)).toBeTruthy();
  });

  it("cannot be refreshed while a run is in progress or by someone who cannot change the profile", async () => {
    await renderClientPage(<Section />, { "/v1/business-copy": { ...LANDED, refreshing: true } });
    expect(await screen.findByText(/is writing them now/)).toBeTruthy();
    expect((screen.getByRole("button", { name: /^Refresh now: / }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("is disabled for a reader", async () => {
    await renderClientPage(<Section canWrite={false} />, { "/v1/business-copy": LANDED });
    expect((await screen.findByRole("button", { name: /^Refresh now: / }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("points the owner at the details once a copy is written and nothing is shown yet", async () => {
    // Each judgement must quote the owner's words, so asking again would read the same details.
    await renderClientPage(<Section />, { "/v1/business-copy": LANDED });
    expect(await screen.findByText(NEEDS_DETAILS)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^Retry: / })).toBeNull();
  });

  it("says it is still learning the business, with a Retry that asks Pip again", async () => {
    const asked = listenToPip();
    await renderClientPage(<Section />, { "/v1/business-copy": { ...LANDED, generated_at: null } });
    expect(await screen.findByText("Still learning what your business does")).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /^Retry: / }));
    });
    expect(asked.map((a) => a.prompt)).toEqual([REFRESH_REQUEST]);
  });

  it("says nothing about learning once the business is judged or while a run writes", async () => {
    const judged = {
      ...LANDED,
      capabilities: { ...LANDED.capabilities, sells: { reason: "A shop.", applies: true } },
    };
    expect(notJudged(judged)).toBe(false);
    expect(notJudged({ ...LANDED, refreshing: true })).toBe(false);
    await renderClientPage(<Section />, { "/v1/business-copy": judged });
    expect(await screen.findByText(lastRefreshed(judged, false, false))).toBeTruthy();
    expect(screen.queryByText("Still learning what your business does")).toBeNull();
  });

  it("says plainly why the last run wrote nothing", async () => {
    const stopped = {
      ...LANDED,
      stop_reason: "allowance_used_up" as const,
      stop_message: "Not refreshed: this month's AI help allowance is used up. Your examples stay as they are.",
    };
    await renderClientPage(<Section />, { "/v1/business-copy": stopped });
    expect(await screen.findByText(/allowance is used up/)).toBeTruthy();
  });
});

describe("the operator's lines", () => {
  const admin: AdminBusinessCopy = {
    ...LANDED,
    model: "gemini-3.1-flash-lite",
    cost_inr: "0.26626",
    absorbed: true,
    last_trigger: "signup",
    last_attempt_at: "2026-10-19T04:30:00Z",
    generated_trigger: "signup",
    last_problems: [],
    capability_overrides: {},
  };

  it("names who paid and why it ran", () => {
    expect(costLine(admin)).toContain("paid by us");
    expect(costLine({ ...admin, absorbed: false })).toContain("from the client's AI allowance");
    expect(writtenLine(admin)).toContain("account created");
    // `tenancy/business_copy.Trigger` has five values; first setup is one of them.
    expect(writtenLine({ ...admin, generated_trigger: "first_run" })).toContain("(first setup)");
    expect(writtenLine({ ...admin, generated_at: null })).toMatch(/^Not yet/);
  });

  it("names who asked for the copy in use, not who asked for the last run (9 Nov 2026)", () => {
    const failedLater = {
      ...admin,
      generated_at: "2026-11-05T12:10:00Z",
      generated_trigger: "refresh",
      last_trigger: "operator",
      last_attempt_at: "2026-11-09T05:00:00Z",
      stop_reason: "answer_unusable" as const,
      stop_message: "Not refreshed: the new examples did not pass our checks, so the ones you have were kept. Try again later.",
    };
    expect(writtenLine(failedLater)).toContain("(the owner asked)");
    expect(writtenLine(failedLater)).not.toContain("operator");
    // The console's own date format, not the copilot's `YYYY-MM-DD HH:mm IST` stamp.
    expect(writtenLine(failedLater)).not.toMatch(/\d{4}-\d{2}-\d{2}/);
    expect(writtenLine(failedLater)).toMatch(/05 Nov/);
    expect(lastRunLine(failedLater)).toMatch(/^09 Nov.*\(an operator asked\): Not refreshed/);
    expect(lastRunLine(admin)).toBeNull();
    // A copy written before the write's trigger was recorded claims no author.
    expect(writtenLine({ ...admin, generated_trigger: null })).not.toContain("(");
  });

  it("says why it is still learning after a refused run", () => {
    expect(learningLine({ ...admin, stop_reason: "answer_unusable" })).toMatch(/did not pass our checks/);
    expect(learningLine({ ...admin, stop_reason: "provider_unavailable" })).toMatch(/did not finish/);
    expect(learningLine({ ...admin, generated_at: null })).toBe("Not worked out yet.");
    expect(learningLine(admin)).toBe("The owner's details do not say yet.");
  });

  it("shows each capability as judged, and says when it is not judged yet", () => {
    expect(capabilityLine({ applies: true, reason: "Callers order oil." })).toBe("Yes");
    expect(capabilityLine({ applies: false, reason: "The app is free." })).toBe("No");
    expect(capabilityLine(admin.capabilities.sells)).toBe("Not checked yet");
    expect(capabilityLine(admin.capabilities.sells, true)).toBe("Not known yet");
  });

  it("keeps the reason for a Yes or No one tap away", () => {
    render(<CapabilityReason reason="Callers order oil." />);
    expect(screen.queryByText("Callers order oil.")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Why?" }));
    expect(screen.getByText("Callers order oil.")).toBeDefined();
  });
});
