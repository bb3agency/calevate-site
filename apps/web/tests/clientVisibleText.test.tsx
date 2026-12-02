import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import AttentionPage from "@/app/c/[slug]/attention/page";
import CallsPage from "@/app/c/[slug]/calls/page";
import { callKindWord } from "@/app/c/[slug]/campaigns/campaignStatus";
import { rowName } from "@/app/c/[slug]/lead-sources/SourcesList";
import type { CallSummary, Me } from "@/lib/api/client";
import { endingLabel, outcomeLabel, sentimentWord } from "@/lib/callReview";
import { CATEGORY_LABEL } from "@/lib/callMoments";
import { defaultStageLabel } from "@/lib/goalStage";
import { capturedValue, sourceLabel } from "@/lib/leadLabels";
import { plainWords, wordsFor } from "@/lib/plainWords";

import { LIST_PATH, listPage, pageFixture } from "./campaignFixtures";
import { EMPTY_NOTIFICATIONS, NOTIFICATIONS_PATH } from "./fixtures/sharedReads";
import { renderClientPage } from "./harness";

/**
 * WHAT A CLIENT SCREEN SHOWS IS WORDS, NEVER OUR INTERNALS (founder, 2 Dec 2026). The copy
 * guards read the source; they cannot see a value the server sends, which is where ids,
 * `snake_case` states and vendor names reached the screen. These render client screens with
 * server data that includes values this build has no words for, and read the visible text.
 */

const UUID = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i;
/** A token joined by underscores (`hung_up_early`): a key, not a word. */
const SNAKE = /\b[a-z][a-z0-9]*_[a-z0-9_]+\b/;
/** Vendors no client text may name (D-679). */
const PROVIDERS = /\b(thinnest(?:ai)?|cartesia|sarvam|gemini|azure|openai|gpt-\d|pipecat|razorpay|deepgram|elevenlabs)\b/i;
/** Internal words that read as ours, not the owner's. */
const INTERNAL = /\b(payload|webhook|schema|tenant|null|undefined|NaN|lead_id|call_id)\b/;

function expectPlain(text: string): void {
  expect(text, "a stored id").not.toMatch(UUID);
  expect(text.match(SNAKE)?.[0] ?? null, "a snake_case key").toBeNull();
  expect(text.match(PROVIDERS)?.[0] ?? null, "a provider name").toBeNull();
  expect(text.match(INTERNAL)?.[0] ?? null, "an internal word").toBeNull();
}

describe("a server key as words", () => {
  it("reads an unknown key as a sentence-case phrase", () => {
    expect(plainWords("hung_up_early")).toBe("Hung up early");
    expect(plainWords("")).toBe("");
    expect(wordsFor({ held: "Kept while paused" }, "held")).toBe("Kept while paused");
    expect(wordsFor({ held: "Kept while paused" }, "constructor")).toBe("Constructor");
  });

  it("gives every shared label helper words for a value it has never seen", () => {
    const unseen = "brand_new_state";
    for (const words of [
      endingLabel(unseen),
      outcomeLabel(unseen) ?? "",
      sentimentWord("very_positive"),
      defaultStageLabel("with_team"),
      sourceLabel("partner_api"),
      callKindWord("transactional"),
      capturedValue({ type: "enum", value: "site_visit" }) ?? "",
      capturedValue({ value: { visit_date: "4 Dec", visit_time: "5 pm" } }) ?? "",
    ]) {
      expectPlain(words);
    }
    expect(defaultStageLabel("hot")).toBe("Goal reached");
  });

  it("names a lead source by its kind and day, not its id", () => {
    const source = { source: "website_form", created_at: "2026-11-03T06:00:00Z" };
    expectPlain(rowName(source));
    expect(rowName(source)).toContain("03 Nov");
  });

  it("calls a key moment's category by an owner's word", () => {
    expect(Object.values(CATEGORY_LABEL)).not.toContain("Details");
  });
});

const ME: Me = {
  user_id: "u1",
  realm: "client",
  role: "owner",
  permissions: ["calls:read", "leads:read", "leads:dispatch"],
  impersonating: false,
  withheld_acts: [],
  organization: { id: "o1", name: "Sri Traders", slug: "acme", status: "active" },
};

function call(over: Partial<CallSummary>): CallSummary {
  return {
    id: "0192f0aa-1111-7000-8000-000000000001",
    agent_id: "0192f0aa-1111-7000-8000-0000000000a1",
    campaign: null,
    inbound_line: null,
    agent_name: "Reception",
    direction: "inbound",
    status: "completed",
    caller_e164: "+919876543210",
    started_at: "2026-08-13T04:30:00Z",
    duration_s: 92,
    outcome_tag: "call_back_booked",
    summary_state: "ready",
    test_call: false,
    sentiment: "positive",
    summary: "Asked for a Tuesday slot.",
    lead_id: "0192f0aa-1111-7000-8000-0000000000b1",
    ...over,
  };
}

describe("client screens with values this build has no words for", () => {
  it("the call log shows statuses and moods as words", async () => {
    const { container } = await renderClientPage(<CallsPage params={Promise.resolve({ slug: "acme" })} />, {
      "/v1/me": ME,
      "/v1/agents": [],
      "/v1/calls/views": { items: [] },
      "/v1/campaigns": [],
      "/v1/inbound-lines": { lines: [] },
      "/v1/calls?limit=100": [
        call({}),
        call({ id: "0192f0aa-1111-7000-8000-000000000002", status: "carrier_rejected", outcome_tag: null }),
        call({ id: "0192f0aa-1111-7000-8000-000000000003", sentiment: "very_positive", outcome_tag: "hung_up_early" }),
      ],
    });
    await screen.findAllByText("+91 98765 43210");
    expect(container.textContent).toContain("Carrier rejected");
    expectPlain(container.textContent ?? "");
  });

  it("the attention queue names a kind it does not know", async () => {
    // Off the wire on purpose: a kind this build's union does not name.
    const item = {
      kind: "number_lapsed",
      id: "0192f0aa-2222-7000-8000-000000000002",
      title: "Your number lapsed",
      detail: "Renew it to keep taking calls.",
      rule: "lapsed",
      occurred_at: "2026-08-12T11:00:00Z",
      href: "/settings",
    };
    const { container } = await renderClientPage(<AttentionPage params={Promise.resolve({ slug: "acme" })} />, {
      "/v1/me": ME,
      "/v1/attention": { total: 1, counts: { number_lapsed: 1 }, items: [item] },
      [NOTIFICATIONS_PATH]: EMPTY_NOTIFICATIONS,
    });
    await screen.findByText("Your number lapsed");
    expect(container.textContent).toContain("Number lapsed");
    expectPlain(container.textContent ?? "");
  });

  it("the campaign list says the kind of call in words", async () => {
    // Off the wire on purpose: a status this build's union does not name.
    const campaign = {
      id: "0192f0aa-2222-7000-8000-000000000010",
      name: "Renewal reminders",
      status: "awaiting_window",
      classification: "service",
      contacts: 200,
      connected: 50,
      launched_at: "2026-08-11T05:00:00Z",
      created_at: "2026-08-10T06:00:00Z",
      consent_provenance_blocker: null,
      pause_reason: null,
    };
    const { container } = await renderClientPage(listPage(), { "/v1/me": ME, [LIST_PATH]: pageFixture([campaign]) });
    await screen.findByRole("link", { name: campaign.name });
    expect(container.textContent).toContain("Service calls");
    expectPlain(container.textContent ?? "");
  });
});
