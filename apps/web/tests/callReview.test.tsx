import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import CallDetailPage from "@/app/c/[slug]/calls/[callId]/page";
import {
  OUTCOME_KIND_WORDS,
  type OutcomeKind,
  activeTurnIdx,
  callOutcome,
  callbackLine,
  callbackWhen,
  goalLine,
  goalNames,
  nextStepLine,
  outcomeReason,
  outcomeWords,
  verdictLead,
} from "@/lib/callReview";
import type { CallDetail, Me } from "@/lib/api/client";

import { NeverAnswers, problem, renderClientPage } from "./harness";

/*
 * The address the page is drawn at. The call's own page wears the WHYB look; the same screen
 * inside a campaign does not (`lib/look.ts`, LEFT_ALONE), and the two mark how the call ended in
 * different places, so a test about that mark says which page it is on.
 */
const CALL_PAGE = "/c/acme/calls/c1";
const IN_A_CAMPAIGN = "/c/acme/campaigns/cmp1";
const nav = vi.hoisted(() => ({ pathname: "/c/acme/calls/c1" }));
vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(window.location.search),
  usePathname: () => nav.pathname,
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn(), back: vi.fn(), forward: vi.fn(), prefetch: vi.fn() }),
}));
afterEach(() => {
  nav.pathname = CALL_PAGE;
});

/** The coloured label in the page's top: the call log's words and colour for how the call ended. */
function resultChip(): HTMLElement {
  const top = document.querySelector('[data-slot="page-top"]');
  const chip = top?.querySelector<HTMLElement>("[data-result]");
  if (!chip) throw new Error("no result label in the page top");
  return chip;
}

/**
 * THE CALL REVIEW (first-call review F-3, founder decisions 4–6): how the call ended in
 * the founder's words with its reason, the English summary with the call's own language
 * one press away, the booked call back with the server's own sentence, ONE primary
 * action, and the transcript read as a script with "Show English" under each line.
 *
 * `tests/callDetail.test.tsx` owns the safety claims on this screen (redaction, numbers
 * never in a link, the raw view's audit); this file owns how the call is READ.
 */

function me(): Me {
  return {
    user_id: "u1",
    realm: "client",
    role: "owner",
    permissions: ["calls:read", "calls:read_raw", "leads:read", "leads:dispatch"],
    impersonating: false,
    withheld_acts: [],
    organization: { id: "o1", name: "Raghava Organics", slug: "acme", status: "active" },
  };
}

function detail(over: Partial<CallDetail> = {}): CallDetail {
  return {
    id: "c1",
    agent_id: "a1",
    campaign: null,
    inbound_line: null,
    agent_name: "Reception",
    direction: "outbound",
    status: "completed",
    caller_e164: "+919876543210",
    started_at: "2026-10-10T12:22:00Z",
    duration_s: 64,
    outcome_tag: "call_back_booked",
    summary_state: "ready",
    test_call: false,
    caller_id_hidden: false,
    forwarding_test: false,
    forwarded_to_phone: false,
    not_placed_reason: null,
    translation_state: "not_needed",
    language: "te-IN",
    sentiment: "neutral",
    summary: "The caller asked whether green chilli is in stock and wants a call back.",
    lead_id: "l1",
    extraction: {},
    captured: [
      { key: "need", label: "What they want", type: "text", core: true, current: true, source: "call", value: "Green chilli" },
      { key: "preferred_time", label: "Preferred time", type: "text", core: true, current: true, source: "call", value: null },
      { key: "quantity", label: "Quantity", type: "text", core: false, current: true, source: "call", value: "2 kg" },
    ],
    extraction_valid: true,
    unclear_fields: [],
    interest_moments_label: "Buying signal",
    next_step_by: null,
    goal: null,
    has_recording: false,
    disclosure_played: true,
    moments: [],
    mistakes: [],
    mistakes_shown: 3,
    mistakes_script: null,
    steps: [],
    quality: null,
    signals: [],
    timeline: null,
    insights: null,
    transcript: [
      { idx: 0, speaker: "agent", text: "Namaskaram.", redacted: true, start_ms: 0, start_approximate: false, likely_cut_off: false },
      { idx: 1, speaker: "caller", text: "Chilli undha?", redacted: true, start_ms: 4000, start_approximate: false, likely_cut_off: false },
    ],
    ...over,
  };
}

const TELUGU = [
  { idx: 0, speaker: "agent" as const, text: "నమస్కారం అండి.", text_en: "Hello.", lang: "te", redacted: true, start_ms: 0, start_approximate: false, likely_cut_off: false },
  { idx: 1, speaker: "agent" as const, text: "ఎలా సహాయం చేయగలను?", text_en: "How can I help?", lang: "te", redacted: true, start_ms: 2000, start_approximate: false, likely_cut_off: false },
  { idx: 2, speaker: "caller" as const, text: "చిల్లీ ఉందా?", text_en: "Do you have chilli?", lang: "te", redacted: true, start_ms: 5000, start_approximate: false, likely_cut_off: false },
];
/** The same lines before any English was written. */
const TELUGU_ONLY = TELUGU.map((turn) => ({ ...turn, text_en: null }));

const page = (
  <CallDetailPage params={Promise.resolve({ slug: "acme", callId: "c1" })} searchParams={Promise.resolve({})} />
);

function routes(call: unknown, over: Record<string, unknown> = {}) {
  return {
    "/v1/me": me(),
    "/v1/agents": [],
    "/v1/calls/c1": call,
    "/v1/calls/c1/callback": { eligible: false, reason: "A call back is already booked.", rule: null },
    ...over,
  };
}

describe("the verdict", () => {
  it("puts the outcome, its reason, the summary and the one action first", async () => {
    await renderClientPage(
      page,
      routes(detail({ lead_name: "Lakshmi" }), {
        "/v1/calls/c1/callback": { eligible: true, reason: null, rule: null, follow_up_number: 1 },
      }),
    );

    const verdict = await screen.findByRole("heading", { name: "Call-back booked" });
    expect(screen.getByText("The caller asked to be called back, and the agent booked it.")).toBeTruthy();
    expect(screen.getByText(/green chilli is in stock/)).toBeTruthy();
    // The lead's name is the title; the number moves to the line under it.
    // First in the page header; the caller's lines in the conversation carry it too.
    expect(screen.getAllByText("Lakshmi")[0].closest("section")).toBeNull();
    expect(screen.getByText("+91 98765 43210")).toBeTruthy();
    // ONE filled action, its label the consequence, and the lead one quiet link away.
    const action = screen.getByRole("link", { name: "Call back now" });
    // It opens Make a call, the one form, with this call filled in.
    expect(action.getAttribute("href")).toBe("/c/acme/make-a-call?call=c1");
    expect(action.className).toContain("bg-action");
    expect(screen.getByRole("link", { name: "Open Lakshmi's lead" })).toBeTruthy();
    // The verdict comes before the conversation.
    const conversation = screen.getByRole("heading", { name: "Conversation" });
    expect(verdict.compareDocumentPosition(conversation) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("names a call back the caller asked for and nobody booked, in the warning tone", async () => {
    await renderClientPage(
      page,
      routes(detail({ outcome_tag: "needs_you", callback_requested: true, callback: null })),
    );
    const heading = await screen.findByRole("heading", { name: "Needs you" });
    expect(heading.className).toContain("text-warn");
    expect(screen.getByText("They asked for a call back. None is booked.")).toBeTruthy();
  });

  it("states the server's refusal as a sentence, not a dead button", async () => {
    await renderClientPage(page, routes(detail()));
    expect(await screen.findByText("A call back is already booked.")).toBeTruthy();
    expect(screen.queryByRole("link", { name: /call back now/i })).toBeNull();
  });

  it("shows the summary in English while the conversation opens as spoken", async () => {
    await renderClientPage(
      page,
      routes(
        detail({
          summary_local: "కాలర్ పచ్చి మిర్చి అడిగారు.",
          summary_language: "te-IN",
          translation_state: "ready",
          transcript: TELUGU,
        }),
      ),
    );
    // The lines open as spoken (D-887); the summary is English whichever way they are read.
    expect((await screen.findByText(/green chilli is in stock/)).getAttribute("lang")).toBe("en");
    expect(screen.queryByText("కాలర్ పచ్చి మిర్చి అడిగారు.")).toBeNull();
    expect(screen.getByText("చిల్లీ ఉందా?").getAttribute("lang")).toBe("te");
    expect(screen.queryByRole("button", { name: /Read it in/ })).toBeNull();
    fireEvent.click(screen.getByRole("radio", { name: "English" }));
    expect(screen.getByText(/green chilli is in stock/).getAttribute("lang")).toBe("en");
  });

  it("shows the call's own summary at once and says its English is on the way (D-931)", async () => {
    const telugu = "కాలర్ పచ్చి మిర్చి అడిగారు.";
    const translating = await renderClientPage(
      page,
      routes(
        detail({
          summary: null,
          summary_local: telugu,
          summary_language: "te-IN",
          translation_state: "pending",
          transcript: TELUGU_ONLY,
        }),
      ),
    );
    expect((await screen.findByText(telugu)).getAttribute("lang")).toBe("te-IN");
    expect(screen.getByText("Translating…").closest("[role=status]")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Call-back booked" })).toBeTruthy();
    translating.unmount();

    await renderClientPage(
      page,
      routes(
        detail({
          summary: null,
          summary_local: telugu,
          summary_language: "te-IN",
          translation_state: "failed",
          transcript: TELUGU_ONLY,
        }),
      ),
    );
    expect(await screen.findByText(telugu)).toBeTruthy();
    expect(screen.getByText("No English yet.")).toBeTruthy();
    expect(screen.queryByText("Translating…")).toBeNull();
  });

  it("gives the next step as the reason a call needs a person, not a task left unfinished", async () => {
    await renderClientPage(
      page,
      routes(
        detail({
          outcome_tag: "needs_you",
          callback_requested: false,
          callback: null,
          next_step: "Confirm the site visit for tomorrow morning.",
          business_outcome: "ready_to_visit",
          business_outcome_label: "Ready to visit",
        }),
      ),
    );
    expect(await screen.findByRole("heading", { name: "Needs you" })).toBeTruthy();
    expect(screen.getByText("Something is left to do. See the next step below.")).toBeTruthy();
    expect(screen.queryByText(/could not finish/)).toBeNull();
    expect(screen.getByText("Confirm the site visit for tomorrow morning.")).toBeTruthy();
  });

  it("says the summary is being written while it is, and says so differently when it failed", async () => {
    const pending = await renderClientPage(
      page,
      routes(detail({ summary: null, summary_state: "pending", outcome_tag: null })),
    );
    expect(await screen.findByText("Writing the summary…")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Reading this call" })).toBeTruthy();
    pending.unmount();

    await renderClientPage(page, routes(detail({ summary: null, summary_state: "failed" })));
    expect(
      await screen.findByText("Couldn't write a summary. The full chat is below."),
    ).toBeTruthy();
  });

  it("never says nothing was said over a call whose conversation it shows", async () => {
    // A reading that came back with no summary is stored `empty`; the turns are still there.
    await renderClientPage(page, routes(detail({ summary: null, summary_local: null, summary_state: "empty" })));
    expect(await screen.findByText("No summary for this call. The full chat is below.")).toBeTruthy();
    expect(screen.queryByText("Nothing was said, so no summary.")).toBeNull();
  });

  it("prints the booked call back with the server's own sentence for why it was not placed", async () => {
    const reason = "Call backs are not placed during your free trial.";
    await renderClientPage(
      page,
      routes(
        detail({
          callback: {
            id: "cb1",
            due_at: "2026-10-10T12:33:00Z",
            status: "refused",
            booked_by: "in_call",
            time_from: null,
            next_try_at: null,
            blocked_reason: reason,
            blocked_rule: "trial_call_back_unavailable",
          },
          next_step: "Call them back about chilli prices.",
        }),
      ),
    );
    expect(await screen.findByText(reason)).toBeTruthy();
    expect(screen.getByText("Not placed")).toBeTruthy();
    expect(screen.getByText("Call them back about chilli prices.")).toBeTruthy();
    // The rule's machine name is for screens that branch, never for a reader.
    expect(document.body.textContent).not.toContain("trial_call_back_unavailable");
  });

  it("marks a free-trial test call", async () => {
    await renderClientPage(page, routes(detail({ test_call: true })));
    expect(await screen.findByText("Test call")).toBeTruthy();
  });
});

describe("the conversation", () => {
  it("reads as a chat: the agent by name on the left, the caller on the right, each line in its language", async () => {
    await renderClientPage(page, routes(detail({ translation_state: "ready", transcript: TELUGU })));
    fireEvent.click(await screen.findByRole("radio", { name: "Telugu" }));
    expect(screen.getByText("నమస్కారం అండి.").getAttribute("lang")).toBe("te");
    const list = screen.getByRole("list", { name: "The conversation, line by line" });
    const runs = Array.from(list.children);
    expect(runs).toHaveLength(2);
    // The speaker is named once per run: the agent's own name, then the caller.
    expect(runs[0].textContent).toContain("Reception");
    expect(runs[0].className).not.toContain("justify-end");
    expect(runs[1].textContent).toContain("Caller");
    expect(runs[1].className).toContain("justify-end");
    expect(list.textContent).toContain("0:05");
  });

  it("never labels the caller's lines with the agent's own name", async () => {
    // "reception" inside "Front Desk Reception", case and punctuation aside.
    await renderClientPage(
      page,
      routes(detail({ agent_name: "Front Desk Reception", lead_name: "reception!", translation_state: "ready", transcript: TELUGU })),
    );
    const list = await screen.findByRole("list", { name: "The conversation, line by line" });
    const caller = Array.from(list.children)[1];
    expect(caller.querySelector("p")?.textContent).toBe("Caller");
  });

  it("labels the caller's lines with the lead's own name", async () => {
    await renderClientPage(page, routes(detail({ lead_name: "Lakshmi", translation_state: "ready", transcript: TELUGU })));
    const list = await screen.findByRole("list", { name: "The conversation, line by line" });
    expect(Array.from(list.children)[1].querySelector("p")?.textContent).toBe("Lakshmi");
  });

  it("marks a time the platform only approximates with a tilde", async () => {
    await renderClientPage(
      page,
      routes(detail({ transcript: [{ ...TELUGU[2], start_approximate: true, likely_cut_off: false }], translation_state: "ready" })),
    );
    expect(await screen.findByText("~0:05")).toBeTruthy();
  });

  it("says under an agent line when the caller probably spoke over it (D-739)", async () => {
    await renderClientPage(
      page,
      routes(
        detail({
          transcript: [
            { ...TELUGU[1], likely_cut_off: true },
            { ...TELUGU[2], likely_cut_off: false },
          ],
          translation_state: "ready",
        }),
      ),
    );
    const note = await screen.findByText(
      "Caller spoke over this part.",
    );
    expect(screen.getAllByText(/caller spoke over this/i)).toHaveLength(1);
    // Under the agent's line, not inside it.
    expect(note.closest("li")?.textContent).toContain("ఎలా సహాయం చేయగలను?");
    expect(note.closest("button")).toBeNull();
  });

  it("switches every line to English with the one switch, and back", async () => {
    await renderClientPage(page, routes(detail({ translation_state: "ready", transcript: TELUGU })));
    // Opens as spoken even with English ready (D-887).
    expect(await screen.findByText("చిల్లీ ఉందా?")).toBeTruthy();
    expect(screen.queryByText("Do you have chilli?")).toBeNull();
    fireEvent.click(screen.getByRole("radio", { name: "English" }));
    expect(screen.getByText("Do you have chilli?").getAttribute("lang")).toBe("en");
    expect(screen.queryByText("చిల్లీ ఉందా?")).toBeNull();
    fireEvent.click(screen.getByRole("radio", { name: "Telugu" }));
    expect(screen.getByText("చిల్లీ ఉందా?")).toBeTruthy();
  });

  it("always offers the switch, and says English is being prepared while it is", async () => {
    await renderClientPage(page, routes(detail({ translation_state: "pending", transcript: TELUGU_ONLY })));
    expect(await screen.findByRole("radio", { name: "Telugu" })).toBeTruthy();
    fireEvent.click(screen.getByRole("radio", { name: "English" }));
    expect(screen.getByText(/English is being prepared/)).toBeTruthy();
    expect(screen.queryByText("చిల్లీ ఉందా?")).toBeNull();
  });

  it("offers Try again when the English failed, and asks the server once", async () => {
    // The server's answer to the poll follows the press, as the real one does.
    let asked = false;
    const { calls } = await renderClientPage(
      page,
      routes(() => detail({ translation_state: asked ? "pending" : "failed", transcript: TELUGU_ONLY }), {
        "POST /v1/calls/c1/translation": () => {
          asked = true;
          return { translation_state: "pending" };
        },
        "/v1/me": { ...me(), permissions: [...me().permissions, "org:manage"] },
      }),
    );
    fireEvent.click(await screen.findByRole("radio", { name: "English" }));
    expect(screen.getByText("Couldn't prepare the English.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText(/English is being prepared/)).toBeTruthy();
    expect(calls.filter((c) => c.method === "POST" && c.path === "/v1/calls/c1/translation")).toHaveLength(1);
  });

  it("names a call from before English existed, and keeps the action from a role that cannot pay for it", async () => {
    await renderClientPage(page, routes(detail({ translation_state: "unavailable", transcript: TELUGU_ONLY })));
    fireEvent.click(await screen.findByRole("radio", { name: "English" }));
    expect(screen.getByText("English is not available for older calls.")).toBeTruthy();
    const button = screen.getByRole("button", { name: "Prepare the English" }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
  });

  it("needs no switch for a call that was in English, and says so", async () => {
    await renderClientPage(page, routes(detail({ language: "en-IN" })));
    expect(await screen.findByText("This call was in English.")).toBeTruthy();
    expect(screen.queryByRole("radio", { name: "English" })).toBeNull();
  });

  it("says when there is no recording, where the player would be", async () => {
    await renderClientPage(page, routes(detail({ has_recording: false })));
    expect(await screen.findByText("There is no recording of this call.")).toBeTruthy();
  });

  it("says nobody spoke on a call that never connected, with no captured details", async () => {
    await renderClientPage(
      page,
      routes(
        detail({
          status: "no_answer",
          outcome_tag: "missed",
          transcript: [],
          summary: null,
          summary_state: "empty",
          captured: [{ key: "need", label: "What they want", type: "text", core: true, current: true, source: "call", value: null }],
        }),
      ),
    );
    expect(await screen.findByText("Nobody spoke on this call")).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "What they told you" })).toBeNull();
  });
});

describe("the rest of the screen", () => {
  it("lists only the details the caller gave, and folds the rest into one quiet line", async () => {
    const base = detail();
    await renderClientPage(
      page,
      routes(
        detail({
          captured: [
            ...base.captured,
            { key: "crop", label: "Crop", type: "text", core: false, current: true, source: "call", value: null },
          ],
        }),
      ),
    );
    expect((await screen.findByText("Quantity")).closest("div")?.textContent).toContain("2 kg");
    expect(screen.queryByText("Not said")).toBeNull();
    expect(screen.getByRole("list", { name: "Not mentioned" }).textContent).toContain("Crop");
  });

  it("never lists a core detail as not mentioned: no script asks for it (23 Nov 2026)", async () => {
    // `detail()` leaves the core "Preferred time" empty and every job detail filled.
    await renderClientPage(page, routes(detail()));
    await screen.findByText("Quantity");
    expect(screen.queryByRole("list", { name: "Not mentioned" })).toBeNull();
  });

  it("gives the caller's own words for a choice none of the choices fitted (D-889)", async () => {
    await renderClientPage(
      page,
      routes(
        detail({
          captured: [
            { key: "need", label: "What they want", type: "text", core: true, current: true, source: "call", value: "A flat" },
            {
              key: "bhk_size",
              label: "BHK",
              type: "enum",
              core: false,
              current: true,
              source: "call",
              value: null,
              unlisted: "6 BHK",
            },
          ],
        }),
      ),
    );
    const row = (await screen.findByText("BHK")).closest("div");
    expect(row?.textContent).toContain("“6 BHK”");
    expect(row?.textContent).toContain("Not one of the choices");
    expect(screen.queryByRole("list", { name: "Not mentioned" })?.textContent ?? "").not.toContain("BHK");
  });

  it("says so in one sentence when the caller gave no details", async () => {
    await renderClientPage(
      page,
      routes(
        detail({
          captured: [{ key: "need", label: "What they want", type: "text", core: true, current: true, source: "call", value: null }],
        }),
      ),
    );
    expect(await screen.findByText("The caller did not give any details on this call.")).toBeTruthy();
    expect(screen.queryByText(/Not mentioned/)).toBeNull();
  });

  it("is a skeleton shaped like the page while the call loads", async () => {
    await renderClientPage(page, routes(new NeverAnswers()));
    expect(await screen.findByText("Loading this call")).toBeTruthy();
  });

  it("keeps the second reading behind a closed disclosure, with no sparkle", async () => {
    const { container } = await renderClientPage(page, routes(detail()));
    const summary = await screen.findByText("A second reading of this call");
    expect(summary.closest("details")?.hasAttribute("open")).toBe(false);
    expect(container.querySelector(".lucide-sparkles")).toBeNull();
  });
});

describe("the business's own outcome (D-836)", () => {
  it("files a plain call under the agent's outcome, and a fact above it", () => {
    expect(outcomeWords({ outcome_tag: "answered", business_outcome_label: "Wants to buy" })).toBe("Wants to buy");
    expect(outcomeWords({ outcome_tag: null, business_outcome_label: "Wants to buy" })).toBe("Wants to buy");
    expect(outcomeWords({ outcome_tag: "needs_you", business_outcome_label: "Wants to buy" })).toBe("Needs you");
    expect(outcomeWords({ outcome_tag: "answered", business_outcome_label: null })).toBe("Answered");
    expect(outcomeWords({ outcome_tag: null })).toBeNull();
  });

  it("no longer says No outcome for a call the model sorted but could not put a fact on", () => {
    expect(
      callOutcome({ status: "completed", outcome_tag: null, summary_state: "ready", business_outcome_label: "Wants to buy" })
        .words,
    ).toBe("Wants to buy");
    expect(callOutcome({ status: "completed", outcome_tag: null, summary_state: "ready" }).words).toBe("Answered");
  });
});

/**
 * THE KIND OF ENDING (founder, 25 Oct 2026): one mapping from structured values to the
 * coloured mark, used by every call list. A likely lead is the agent's own outcome moving
 * the lead to interested or hot — never the label's words.
 */
describe("the kind of ending a call had", () => {
  const done = { status: "completed", summary_state: "ready" } as const;
  const cases: [string, Parameters<typeof callOutcome>[0], string, OutcomeKind][] = [
    [
      "an outcome that moves the lead to interested",
      { ...done, outcome_tag: "answered", business_outcome: "site_visit", business_outcome_label: "Site visit agreed", business_outcome_lead_status: "interested" },
      "Site visit agreed",
      "interested",
    ],
    [
      "an outcome that moves the lead to hot",
      { ...done, outcome_tag: null, business_outcome: "ready", business_outcome_label: "Ready to pay", business_outcome_lead_status: "hot" },
      "Ready to pay",
      "hot",
    ],
    [
      "a lead the call needs a person for keeps its outcome",
      { ...done, outcome_tag: "needs_you", business_outcome: "wants_to_buy", business_outcome_label: "Wants to buy or book", business_outcome_lead_status: "interested" },
      "Wants to buy or book",
      "interested",
    ],
    ["a booked call back", { ...done, outcome_tag: "call_back_booked", business_outcome_label: "Interested", business_outcome_lead_status: "interested" }, "Call-back booked", "call_back"],
    ["a hand-over to a person", { ...done, outcome_tag: "transferred" }, "Transferred", "transferred"],
    [
      "an outcome that only marks contact",
      { ...done, outcome_tag: "answered", business_outcome: "asked_for_information", business_outcome_label: "Asked for information", business_outcome_lead_status: "contacted" },
      "Asked for information",
      "neutral",
    ],
    ["a plain answered call", { ...done, outcome_tag: "answered" }, "Answered", "neutral"],
    ["needs you with nothing else known", { ...done, outcome_tag: "needs_you" }, "Answered", "neutral"],
    ["an outcome on no list", { ...done, outcome_tag: "answered", business_outcome: "gone", business_outcome_label: "Gone", business_outcome_lead_status: null }, "Gone", "neutral"],
    ["a call still being read", { status: "completed", summary_state: "pending", outcome_tag: null }, "Being read", "neutral"],
    ["a live call", { status: "in_progress", outcome_tag: null }, "On the line", "neutral"],
    ["an early hang-up", { ...done, outcome_tag: "hung_up_early", business_outcome_label: "Interested", business_outcome_lead_status: "interested" }, "Hung up early", "hung_up_early"],
    [
      "the starting set's not interested",
      { ...done, outcome_tag: "answered", business_outcome: "not_interested", business_outcome_label: "Not interested", business_outcome_lead_status: "contacted" },
      "Not interested",
      "said_no",
    ],
    ["a missed call", { status: "no_answer", outcome_tag: "missed" }, "Missed", "not_connected"],
    ["a busy line", { status: "busy", outcome_tag: null }, "Busy", "not_connected"],
    ["a call that did not connect", { status: "failed", outcome_tag: null }, "Did not connect", "not_connected"],
    ["a status this build has never heard of", { status: "teleported", outcome_tag: null }, "Teleported", "neutral"],
  ];
  it.each(cases)("%s", (_name, call, words, kind) => {
    expect(callOutcome(call)).toEqual({ words, kind });
  });

  it("names every kind in the legend's words", () => {
    expect(Object.keys(OUTCOME_KIND_WORDS).sort()).toEqual(["call_back", "hot", "hung_up_early", "interested", "neutral", "not_connected", "said_no", "transferred"]);
  });
});

describe("the business's own outcome on the verdict (D-836)", () => {

  it("heads the verdict with the fact and names the business outcome under it", async () => {
    await renderClientPage(
      page,
      routes(detail({ outcome_tag: "call_back_booked", business_outcome: "wants_to_buy", business_outcome_label: "Wants to buy" })),
    );
    await screen.findByRole("heading", { name: "Call-back booked" });
    expect(screen.getByText("Wants to buy")).toBeTruthy();
    expect(screen.getByText(/For your business:/)).toBeTruthy();
  });

  it("heads the verdict with the business outcome on a call that only answered", async () => {
    await renderClientPage(
      page,
      routes(detail({ outcome_tag: "answered", business_outcome: "wants_to_buy", business_outcome_label: "Wants to buy" })),
    );
    await screen.findByRole("heading", { name: "Wants to buy" });
    expect(screen.queryByText(/For your business:/)).toBeNull();
  });

  const wantsToBuy = (outcome_tag: CallDetail["outcome_tag"]) =>
    detail({
      outcome_tag,
      business_outcome: "wants_to_buy",
      business_outcome_label: "Wants to buy",
      business_outcome_lead_status: "interested",
    });

  it("carries the call log's mark beside the same words, and none beside Needs you", async () => {
    nav.pathname = IN_A_CAMPAIGN;
    await renderClientPage(page, routes(wantsToBuy("answered")));
    const heading = await screen.findByRole("heading", { name: "Wants to buy" });
    expect(heading.querySelector('[data-kind="interested"][aria-hidden]')).not.toBeNull();
  });

  it("puts the mark on the business outcome when Needs you heads the verdict", async () => {
    nav.pathname = IN_A_CAMPAIGN;
    await renderClientPage(page, routes(wantsToBuy("needs_you")));
    const heading = await screen.findByRole("heading", { name: "Needs you" });
    expect(heading.querySelector("[data-kind]")).toBeNull();
    expect(screen.getByText("Wants to buy").querySelector('[data-kind="interested"]')).not.toBeNull();
  });

  it("on the call's own page, marks how it ended once, as the call log's label in the page top", async () => {
    await renderClientPage(page, routes(wantsToBuy("needs_you")));
    const heading = await screen.findByRole("heading", { name: "Needs you" });
    expect(heading.querySelector("[data-kind]")).toBeNull();
    const chip = resultChip();
    expect(chip.textContent).toBe("Wants to buy");
    expect(chip.dataset.result).toBe("interested");
    // The verdict says the same words without a second mark.
    const aside = screen.getByText(/For your business:/);
    expect(aside.textContent).toContain("Wants to buy");
    expect(aside.querySelector("[data-kind]")).toBeNull();
  });
});

describe("a call that reached its goal and booked a call back (29 Nov 2026 call page)", () => {
  const reached = { goal: "Set-up completed", reached: "yes" as const, reason: "They said the total on the Dashboard" };
  const booked: NonNullable<CallDetail["callback"]> = {
    id: "cb1",
    due_at: "2026-12-01T04:30:00Z",
    status: "scheduled",
    booked_by: "in_call",
    time_from: "caller",
    next_try_at: "2026-12-01T04:30:00Z",
  };

  const goalAndCallBack = () =>
    detail({
      goal: reached,
      callback: booked,
      business_outcome: "tech_help",
      business_outcome_label: "Technical assistance provided",
    });

  it("leads with the goal and keeps the call back as the next step", async () => {
    nav.pathname = IN_A_CAMPAIGN;
    await renderClientPage(page, routes(goalAndCallBack()));
    const heading = await screen.findByRole("heading", { name: "Goal reached" });
    expect(heading.querySelector("[data-kind]")).toBeNull();
    expect(screen.getByText("They said the total on the Dashboard.")).toBeTruthy();
    expect(screen.queryByText("The caller asked to be called back, and the agent booked it.")).toBeNull();
    // Said once, in the heading: the goal's row keeps only the aim.
    expect(screen.getAllByText("Goal reached")).toHaveLength(1);
    expect(screen.getByText("Aim: Set-up completed")).toBeTruthy();
    // The call back is still there, with the call log's mark for it.
    const when = screen.getByText(/^Booked for /);
    expect(when.querySelector('[data-kind="call_back"]')).not.toBeNull();
    expect(screen.getByText("Technical assistance provided")).toBeTruthy();
  });

  it("on the call's own page, leaves the call back's mark to the label in the page top", async () => {
    await renderClientPage(page, routes(goalAndCallBack()));
    const heading = await screen.findByRole("heading", { name: "Goal reached" });
    expect(heading.querySelector("[data-kind]")).toBeNull();
    expect(screen.getAllByText("Goal reached")).toHaveLength(1);
    expect(resultChip().dataset.result).toBe("callback");
    expect(screen.getByText(/^Booked for /).querySelector("[data-kind]")).toBeNull();
  });

  it("names what got done when the agent's own outcome is the goal", () => {
    const lead = verdictLead({
      outcome_tag: "call_back_booked",
      status: "completed",
      summary_state: "ready",
      callback_requested: true,
      callback: booked,
      business_outcome_label: "App installed successfully",
      goal: { goal: "App installed successfully, Considering App Usage", reached: "yes", reason: null },
    });
    expect(lead).toEqual({
      heading: "App installed successfully",
      reason: "The call did what it set out to do.",
      goalLed: true,
    });
  });

  it("keeps Call-back booked first when the goal was not reached or not judged", () => {
    const base = {
      outcome_tag: "call_back_booked" as const,
      status: "completed",
      summary_state: "ready" as const,
      callback_requested: true,
      callback: booked,
    };
    for (const goal of [null, { ...reached, reached: "no" as const }, { ...reached, reached: "unclear" as const }]) {
      expect(verdictLead({ ...base, goal })).toMatchObject({ heading: "Call-back booked", goalLed: false });
    }
    // Every other outcome reads as before, goal or not.
    expect(verdictLead({ ...base, outcome_tag: "needs_you", goal: reached }).heading).toBe("Needs you");
  });

  it("still files the call under the call back in the call log", () => {
    expect(callOutcome({ status: "completed", outcome_tag: "call_back_booked" })).toEqual({
      words: "Call-back booked",
      kind: "call_back",
    });
  });
});

describe("what the reading says after the call (4 Nov 2026 call review)", () => {
  const callback = (over: Partial<NonNullable<CallDetail["callback"]>> = {}): NonNullable<CallDetail["callback"]> => ({
    id: "cb1",
    // 7:00 pm IST on Thu 6 Nov 2026.
    due_at: "2026-11-06T13:30:00Z",
    status: "scheduled",
    booked_by: "after_call",
    time_from: "caller",
    next_try_at: "2026-11-06T13:30:00Z",
    ...over,
  });
  const NOW = new Date("2026-11-05T10:00:00Z");

  it("says a step that waits on the caller is theirs, and does not call it a job for the owner", async () => {
    await renderClientPage(
      page,
      routes(
        detail({
          outcome_tag: "hung_up_early",
          callback: null,
          next_step: "Wait for them to message on WhatsApp if they get stuck.",
          next_step_by: "caller",
        }),
      ),
    );
    expect(await screen.findByText("Wait for them to message on WhatsApp if they get stuck.", { exact: false })).toBeTruthy();
    expect(screen.getByText("Up to them. Nothing for you to do.")).toBeTruthy();
    expect(screen.queryByText("Needs you")).toBeNull();
    expect(screen.queryByText("Something is left to do. See the next step below.")).toBeNull();
    // The step and its note are separate words in the text, not "stuck.Up to them".
    const step = screen.getByText("Next step").nextElementSibling!;
    expect(step.textContent).toContain("stuck. Up to them.");
  });

  it("says once that nothing is left for the owner on an answered call (19 Nov 2026 call review)", async () => {
    await renderClientPage(
      page,
      routes(
        detail({
          outcome_tag: "answered",
          callback: null,
          next_step: "They will get in touch if they need help while using the app.",
          next_step_by: "caller",
        }),
        {
          "/v1/calls/c1/callback": {
            eligible: false,
            reason: "The agent dealt with this call, so no call-back is due.",
            rule: "callback_not_needed",
          },
        },
      ),
    );
    expect(await screen.findByText("The agent handled the call. Nothing more was asked of you.")).toBeTruthy();
    expect(screen.getByText("They will get in touch if they need help while using the app.")).toBeTruthy();
    expect(screen.queryByText("Up to them. Nothing for you to do.")).toBeNull();
    expect(screen.queryByText("The agent dealt with this call, so no call-back is due.")).toBeNull();
  });

  it("keeps a call-back refusal that says something the verdict does not", async () => {
    await renderClientPage(
      page,
      routes(detail({ outcome_tag: "transferred", callback: null }), {
        "/v1/calls/c1/callback": {
          eligible: false,
          reason: "This call was handed to a person on your team, so no call-back is due.",
          rule: "callback_not_needed",
        },
      }),
    );
    expect(
      await screen.findByText("This call was handed to a person on your team, so no call-back is due."),
    ).toBeTruthy();
  });

  it("puts the owner on a step the business must take", async () => {
    await renderClientPage(
      page,
      routes(detail({ outcome_tag: "needs_you", callback: null, next_step: "Call them back.", next_step_by: "business" })),
    );
    expect(await screen.findByText("Something is left to do. See the next step below.")).toBeTruthy();
    const step = screen.getByText("Next step").nextElementSibling!;
    // An instruction to the owner needs no "You:" in front (6 Nov 2026 call review).
    expect(step.textContent).toBe("Call them back.");
  });

  it("shows no step for nobody, and keeps the older rule for a call read before who-acts", () => {
    expect(nextStepLine({ next_step: "Nothing more.", next_step_by: "nobody" })).toBeNull();
    expect(nextStepLine({ next_step: "Confirm the visit.", next_step_by: null })).toEqual({
      text: "Confirm the visit.",
      note: null,
    });
    const base = { outcome_tag: "needs_you", callback_requested: false, callback: null, summary_state: "ready", status: "completed" } as const;
    expect(outcomeReason({ ...base, next_step: "Confirm", next_step_by: null })).toBe(
      "Something is left to do. See the next step below.",
    );
    expect(outcomeReason({ ...base, next_step: "Wait", next_step_by: "caller" })).not.toContain("next step");
  });

  it("shows the campaign goal's verdict with its one-line reason", async () => {
    await renderClientPage(
      page,
      routes(
        detail({
          goal: {
            goal: "App installed successfully",
            reached: "yes",
            reason: "They installed it before the call and use it.",
          },
        }),
      ),
    );
    expect(await screen.findByText("Goal reached")).toBeTruthy();
    expect(screen.getByText("Aim: App installed successfully")).toBeTruthy();
    expect(screen.getByText("They installed it before the call and use it.")).toBeTruthy();
  });

  it("shows no goal line for a call not judged against it", () => {
    expect(goalLine({ goal: "App installed successfully", reached: null, reason: null })).toBeNull();
    expect(goalLine(null)).toBeNull();
    expect(goalLine({ goal: "Visit booked", reached: "unclear", reason: null })).toEqual({
      verdict: "Goal unclear",
      goals: ["Visit booked"],
      reason: null,
    });
  });

  it("puts each goal on its own line and the reason in its own sentence (F-6)", () => {
    expect(
      goalLine({
        goal: "App installed successfully, Considering App Usage",
        reached: "no",
        reason: "The caller was confused about the login",
      }),
    ).toEqual({
      verdict: "Goal not reached",
      goals: ["App installed successfully", "Considering App Usage"],
      reason: "The caller was confused about the login.",
    });
    // A goal sentence with a comma in it is one goal.
    expect(goalNames("Call back on Monday, after 5pm")).toEqual(["Call back on Monday, after 5pm"]);
  });

  it("says a call back is booked, for when, and that they asked for that time", () => {
    const line = callbackLine(callback(), NOW);
    expect(line.state).toBe(`Booked for ${callbackWhen("2026-11-06T13:30:00Z")}`);
    expect(line.state).toContain("6 Nov");
    expect(line.why).toBe("They asked to be called at this time.");
    expect(line.overdue).toBe(false);
  });

  it("says who booked it when they named no time, or when the call or the team did", () => {
    expect(callbackLine(callback({ time_from: "default" }), NOW).why).toBe(
      "They asked to talk later but didn't say when.",
    );
    expect(callbackLine(callback({ booked_by: "in_call", time_from: null }), NOW).why).toBe(
      "The agent booked it on the call.",
    );
    expect(callbackLine(callback({ booked_by: "person", time_from: null }), NOW).why).toBe("Booked by your team.");
  });

  it("says a call back waiting for calling hours waits, and when it goes out, never late", () => {
    const reason = "Calling hours had closed, so it waits until they open again (9 am to 9 pm).";
    const line = callbackLine(
      callback({
        due_at: "2026-11-04T16:00:00Z",
        next_try_at: "2026-11-05T03:30:00Z",
        blocked_reason: reason,
        blocked_rule: "calling_hours",
      }),
      new Date("2026-11-04T18:00:00Z"),
    );
    expect(line.reason).toBe(reason);
    expect(line.nextTry).toBe(`Next try ${callbackWhen("2026-11-05T03:30:00Z")}`);
    expect(line.overdue).toBe(false);
    expect(line.state).not.toContain("Overdue");
  });

  it("renders the booked call back's lines on the call page without the rule's name", async () => {
    await renderClientPage(page, routes(detail({ callback: callback({ time_from: "default" }) })));
    expect(await screen.findByText("They asked to talk later but didn't say when.")).toBeTruthy();
    expect(screen.getByText(/^Booked for /)).toBeTruthy();
    expect(document.body.textContent).not.toContain("after_call");
  });

  it("names each unclear detail with its reason", async () => {
    await renderClientPage(
      page,
      routes(
        detail({
          extraction_valid: false,
          unclear_fields: [
            {
              key: "satisfaction",
              label: "Satisfaction level",
              kind: "not_a_choice",
              reason: "What they said is not one of this detail's choices.",
            },
          ],
        }),
      ),
    );
    expect(await screen.findByText("Satisfaction level")).toBeTruthy();
    expect(screen.getByText(": What they said is not one of this detail's choices.")).toBeTruthy();
    expect(screen.queryByText("Some details came through unclear.")).toBeNull();
    expect(document.body.textContent).not.toContain("not_a_choice");
  });

  it("says plainly when the whole reading failed", async () => {
    await renderClientPage(page, routes(detail({ extraction_valid: false, unclear_fields: [] })));
    expect(await screen.findByText("We couldn't read this call's details. Check the chat below.")).toBeTruthy();
  });

  it("tags a name that came from the campaign list", async () => {
    await renderClientPage(
      page,
      routes(
        detail({
          captured: [
            { key: "caller_name", label: "Caller name", type: "text", core: true, current: true, source: "list", value: "Akshita" },
            { key: "need", label: "What they want", type: "text", core: true, current: true, source: "call", value: "Help with the app" },
          ],
        }),
      ),
    );
    expect(await screen.findByText("From your list")).toBeTruthy();
    expect(screen.getAllByText(/^From your/)).toHaveLength(1);
  });
});

describe("the call back and the details, round two", () => {
  const booked: NonNullable<CallDetail["callback"]> = {
    id: "cb1",
    due_at: "2026-11-05T14:56:00Z",
    status: "scheduled",
    booked_by: "after_call",
    time_from: "default",
    next_try_at: "2026-11-05T14:56:00Z",
  };

  it("does not say the agent booked a call back the reading booked after the call", async () => {
    await renderClientPage(page, routes(detail({ outcome_tag: "call_back_booked", callback: booked })));
    expect(await screen.findByText("They asked to talk again later, so a call back is booked.")).toBeTruthy();
    expect(screen.queryByText("The caller asked to be called back, and the agent booked it.")).toBeNull();
  });

  it("cancels the booked call back from the call, after asking", async () => {
    const { calls } = await renderClientPage(
      page,
      routes(detail({ outcome_tag: "call_back_booked", callback: booked }), {
        "DELETE /v1/callbacks/cb1": { id: "cb1", status: "cancelled" },
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Cancel call-back" }));
    const dialog = await screen.findByRole("dialog", { name: "Cancel this call-back?" });
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
    fireEvent.click(within(dialog).getByRole("button", { name: "Yes, cancel it" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(calls.some((c) => c.method === "DELETE" && c.path === "/v1/callbacks/cb1")).toBe(true);
  });

  it("keeps the dialog and says why when it can no longer be cancelled", async () => {
    await renderClientPage(
      page,
      routes(detail({ outcome_tag: "call_back_booked", callback: booked }), {
        "DELETE /v1/callbacks/cb1": problem(409, {
          type: "https://calevate.tech/problems/callback_not_stoppable",
          title: "This call-back can no longer be cancelled.",
        }),
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Cancel call-back" }));
    const dialog = await screen.findByRole("dialog", { name: "Cancel this call-back?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Yes, cancel it" }));
    expect(await within(dialog).findByText(/can no longer be cancelled/)).toBeTruthy();
  });

  it("keeps that dialog when the page learns the call-back is ringing, then says so", async () => {
    let status: "scheduled" | "dialing" = "scheduled";
    await renderClientPage(
      page,
      routes(null, {
        "/v1/calls/c1": () => detail({ outcome_tag: "call_back_booked", callback: { ...booked, status } }),
        "DELETE /v1/callbacks/cb1": () => {
          status = "dialing";
          return problem(409, {
            type: "https://calevate.tech/problems/callback_not_stoppable",
            title: "This call-back can no longer be cancelled.",
          });
        },
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Cancel call-back" }));
    fireEvent.click(await screen.findByRole("button", { name: "Yes, cancel it" }));
    const dialog = await screen.findByRole("dialog", { name: "Cancel this call-back?" });
    await waitFor(() => expect(screen.queryByRole("button", { name: "Cancel call-back" })).toBeNull());
    expect(within(dialog).getByText(/can no longer be cancelled/)).toBeTruthy();
    // The server calls it final, so the button does not offer to try again.
    expect(within(dialog).getByRole("button", { name: "Yes, cancel it" }).textContent).not.toContain("Try again");
    fireEvent.click(within(dialog).getByRole("button", { name: "Keep it" }));
    await waitFor(() => expect(document.activeElement?.id).toBe("call-verdict"));
  });

  it("says the call back they asked for was cancelled, not that nothing was asked", () => {
    const answered = detail({ outcome_tag: "answered", callback: { ...booked, status: "cancelled" } });
    expect(outcomeReason(answered)).toBe("They asked to talk later. That call-back was cancelled.");
    expect(outcomeReason({ ...answered, callback: { ...booked, status: "cancelled", booked_by: "person" } })).toBe(
      "Your team booked a call back. It was cancelled.",
    );
    expect(outcomeReason({ ...answered, callback: null })).toBe(
      "The agent handled the call. Nothing more was asked of you.",
    );
  });

  it("leaves the keyboard on the new outcome once it is cancelled", async () => {
    let gone = false;
    await renderClientPage(
      page,
      routes(null, {
        "/v1/calls/c1": () =>
          gone
            ? detail({ outcome_tag: "answered", callback: { ...booked, status: "cancelled" } })
            : detail({ outcome_tag: "call_back_booked", callback: booked }),
        "DELETE /v1/callbacks/cb1": () => {
          gone = true;
          return { id: "cb1", status: "cancelled" };
        },
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Cancel call-back" }));
    fireEvent.click(await screen.findByRole("button", { name: "Yes, cancel it" }));
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Answered" })));
  });

  it("starts Move from the day and time it is booked for", async () => {
    // 1:33 pm India time, ten days on: the next quarter hour is the nearest one offered.
    const day = new Date(Date.now() + 10 * 86_400_000).toISOString().slice(0, 10);
    const { calls } = await renderClientPage(
      page,
      routes(detail({ outcome_tag: "call_back_booked", callback: { ...booked, due_at: `${day}T08:03:00Z` } }), {
        "PATCH /v1/callbacks/cb1": { id: "cb1", status: "scheduled", requested_at: `${day}T08:15:00Z` },
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Move" }));
    fireEvent.click(await screen.findByRole("button", { name: "Move it" }));
    await waitFor(() =>
      expect(calls.find((c) => c.method === "PATCH")?.body).toBe(JSON.stringify({ at: `${day}T13:45:00+05:30` })),
    );
  });

  it("links to what stops it being called back", async () => {
    await renderClientPage(
      page,
      routes(detail({ outcome_tag: "needs_you" }), {
        "/v1/calls/c1/callback": { eligible: false, reason: "We have not yet verified this business.", rule: "kyc_missing" },
      }),
    );
    const link = await screen.findByRole("link", { name: "Verify your business" });
    expect(link.getAttribute("href")).toContain("/verify-business");
  });

  it("moves it from the call too", async () => {
    const { calls } = await renderClientPage(
      page,
      routes(detail({ outcome_tag: "call_back_booked", callback: booked }), {
        "PATCH /v1/callbacks/cb1": { id: "cb1", status: "scheduled", requested_at: "2026-11-06T05:30:00Z" },
      }),
    );
    fireEvent.click(await screen.findByRole("button", { name: "Move" }));
    fireEvent.click(await screen.findByRole("button", { name: "Move it" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH" && c.path === "/v1/callbacks/cb1")).toBe(true));
  });

  it.each(["dialing", "completed", "cancelled"] as const)("offers neither once it is %s", async (status) => {
    await renderClientPage(page, routes(detail({ outcome_tag: "answered", callback: { ...booked, status } })));
    await screen.findByRole("heading", { name: "Conversation" });
    expect(screen.queryByRole("button", { name: "Cancel call-back" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Move" })).toBeNull();
  });

  it("says nothing about calling back on a test call", async () => {
    const refusal = "This was a test call, so there is no one to call back.";
    await renderClientPage(
      page,
      routes(detail({ outcome_tag: "hung_up_early", callback: null }), {
        "/v1/calls/c1/callback": { eligible: false, reason: refusal, rule: "callback_test_call" },
      }),
    );
    await screen.findByRole("heading", { name: "Conversation" });
    expect(screen.queryByText(refusal)).toBeNull();
  });
  it("does not repeat the booked call back as a refusal under the action", async () => {
    const refusal = "A call back is already booked for 05 Nov at 20:26 (IST). It will be placed then.";
    await renderClientPage(
      page,
      routes(detail({ outcome_tag: "call_back_booked", callback: booked }), {
        "/v1/calls/c1/callback": { eligible: false, reason: refusal, rule: "callback_already_booked" },
      }),
    );
    expect(await screen.findByText(/^Booked for /)).toBeTruthy();
    expect(screen.queryByText(refusal)).toBeNull();
  });

  it("says when calling back opens, beside the call back icon", async () => {
    const reason = "Calls can only be placed between 9 am and 9 pm. You can call back from 9:00 am tomorrow.";
    await renderClientPage(
      page,
      routes(detail({ outcome_tag: "answered", callback: null }), {
        "/v1/calls/c1/callback": { eligible: false, reason, rule: "calling_hours", opens_at: "2026-11-05T03:30:00Z" },
      }),
    );
    const line = await screen.findByText(reason);
    expect(line.querySelector("svg")).not.toBeNull();
  });

  it("lists an unclear detail once, under its reason, not also as not mentioned", async () => {
    await renderClientPage(
      page,
      routes(
        detail({
          captured: [
            { key: "need", label: "What they want", type: "text", core: true, current: true, source: "call", value: "Help" },
            { key: "satisfaction", label: "Satisfaction level", type: "text", core: false, current: true, source: "call", value: null },
            { key: "suggestions", label: "Suggestions", type: "text", core: false, current: true, source: "call", value: null },
          ],
          extraction_valid: false,
          unclear_fields: [
            { key: "satisfaction", label: "Satisfaction level", kind: "unreadable", reason: "Their answer could not be read." },
          ],
        }),
      ),
    );
    expect(await screen.findByText("Satisfaction level")).toBeTruthy();
    const notMentioned = screen.getByRole("list", { name: "Not mentioned" });
    expect(notMentioned.textContent).toContain("Suggestions");
    expect(notMentioned.textContent).not.toContain("Satisfaction level");
  });
});

describe("key moments (6 Nov 2026 call review)", () => {
  const blank = {
    at_ms: 4_000,
    turn_idx: 1,
    kind: "complaint",
    category: "attention",
    label: "  ",
    source: "model",
    precision: "approximate",
    importance: 2,
  } as const;

  it("never draws a moment with no words, and keeps the rest readable when copied", async () => {
    await renderClientPage(
      page,
      routes(
        detail({
          has_recording: true,
          moments: [blank, { ...blank, label: "Asked how to use the app" }, blank],
        }),
      ),
    );
    const heading = await screen.findByRole("heading", { name: "Key moments" });
    const list = heading.closest("section")!.querySelector("ol")!;
    expect(list.querySelectorAll("li")).toHaveLength(1);
    expect(list.textContent).toContain("Asked how to use the app");
    // A copied list kept its numbers and lost its words while the rows were `select-none`.
    expect(list.querySelector("button")).toBeTruthy();
    expect(list.querySelector(".select-none")).toBeNull();
  });

  it("hides the section when every moment is blank", async () => {
    await renderClientPage(page, routes(detail({ moments: [blank, blank, blank] })));
    await screen.findByRole("heading", { name: "Conversation" });
    expect(screen.queryByRole("heading", { name: "Key moments" })).toBeNull();
  });
});

describe("the line lit while the recording plays (19 Nov 2026 call page)", () => {
  // A caller line the platform timed only by when they stopped has no start and plays
  // from the line before it (`crm/turn_times`).
  const line = (idx: number, speaker: "agent" | "caller", text: string, start: number | null, from: number | null) => ({
    idx,
    speaker,
    text,
    text_en: null,
    lang: "en",
    redacted: true,
    start_ms: start,
    play_from_ms: from,
    start_approximate: true,
    likely_cut_off: false,
  });
  // The agent line is 40 characters, about 2 s to say; the next placed line is at 20 s.
  const turns = [
    line(0, "agent", "Hello, I am calling about the app today.", 1000, 1000),
    line(1, "caller", "Go ahead.", null, 1000),
    line(2, "agent", "Are you using it?", 20_000, 20_000),
  ];

  it("lights the caller's line once the line before it has been said", () => {
    expect(activeTurnIdx(turns, 1500)).toBe(0);
    expect(activeTurnIdx(turns, 4000)).toBe(1);
    expect(activeTurnIdx(turns, 21_000)).toBe(2);
  });

  it("lights the line pressed, not the line it plays from", () => {
    const pressed = { idx: 1, fromMs: 1000 };
    expect(activeTurnIdx(turns, 1000, pressed)).toBe(1);
    expect(activeTurnIdx(turns, 1500, pressed)).toBe(1);
    expect(activeTurnIdx(turns, 20_500, pressed)).toBe(2);
    expect(activeTurnIdx(turns, 500, pressed)).toBeNull();
  });

  it("never opens a caller line's window past halfway to the next placed line", () => {
    const long = [line(0, "agent", "x".repeat(400), 0, 0), line(1, "caller", "Yes.", null, 0), line(2, "agent", "Good.", 4000, 4000)];
    expect(activeTurnIdx(long, 1500)).toBe(0);
    expect(activeTurnIdx(long, 2500)).toBe(1);
  });
});
