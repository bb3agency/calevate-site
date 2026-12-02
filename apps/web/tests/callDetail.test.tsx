import { QueryClient } from "@tanstack/react-query";
import { act, fireEvent, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import CallDetailPage from "@/app/c/[slug]/calls/[callId]/page";
import type { CallDetail, Me } from "@/lib/api/client";

import { problem, renderClientPage } from "./harness";

/**
 * The call detail screen — the only screen in the product that renders a TRANSCRIPT,
 * and therefore the one where a wrong render is a reportable data incident rather than
 * a bad afternoon.
 *
 * The claims below are mostly NEGATIVE and ranked by what a wrong answer costs:
 *
 * 1. The REDACTED transcript is what renders by default. Hard rule 5 makes
 *    `text_redacted` the default view in every API response; a screen that quietly
 *    fetched the unredacted endpoint instead would satisfy every visual review and
 *    breach the rule on every page load.
 * 2. No raw caller number reaches the DOM, and none reaches an `href`. A URL outlives
 *    the page: it is in history, in the referrer, and in whatever log sits in front of
 *    us (hard rule 6).
 * 3. A failed detail request renders a REFUSAL, never an empty transcript. "This call
 *    had no conversation" sends an owner to check their agent; "we could not read this
 *    call" sends them to us. Only one of those is true, and the failure mode of every
 *    naive `data?.transcript ?? []` is to print the wrong one.
 * 4. The raw-transcript control is refused, before the click, for a session without
 *    `calls:read_raw` — and refusing it means the request is never made, not that the
 *    403 is styled nicely.
 * 5. When the raw view IS opened and the server refuses, the redacted turns stay on
 *    screen. A permission failure that blanks the transcript reads as data loss.
 */

function me(over: Partial<Me> = {}): Me {
  return {
    user_id: "u1",
    realm: "client",
    role: "owner",
    permissions: ["calls:read", "calls:read_raw", "leads:read"],
    impersonating: false,
    withheld_acts: [],
    organization: {
      id: "o1",
      name: "Sri Clinic",
      slug: "acme",
      status: "active",
    },
    ...over,
  };
}

/** The staff role: `calls:read` but never `calls:read_raw` (core/rbac.py). */
const STAFF = me({ role: "staff", permissions: ["calls:read", "leads:read"] });

/** The digits that must never appear, in any grouping. */
const RAW_NUMBER = "9876543210";

function detail(over: Partial<CallDetail> = {}): CallDetail {
  return {
    id: "c1",
    agent_id: "a1",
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
    caller_id_hidden: false,
    forwarding_test: false,
    forwarded_to_phone: false,
    not_placed_reason: null,
    translation_state: "not_needed",
    language: "te-IN",
    sentiment: "positive",
    summary: "Caller asked for a Tuesday slot.",
    lead_id: "l1",
    extraction: { patient_name: "Ravi", slot: "Tuesday 5pm" },
    captured: [
      { key: "need", label: "What they want", type: "text", core: true, current: true, source: "call", value: null },
      { key: "patient_name", label: "Patient name", type: "text", core: false, current: true, source: "call", value: "Ravi" },
      { key: "slot", label: "Slot", type: "text", core: false, current: true, source: "call", value: "Tuesday 5pm" },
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
      {
        idx: 0,
        speaker: "agent",
        start_approximate: false, likely_cut_off: false,
        text: "Namaskaram, this is an AI assistant.",
        redacted: true,
      },
      {
        idx: 1,
        speaker: "caller",
        start_approximate: false, likely_cut_off: false,
        text: "My number is [redacted].",
        redacted: true,
      },
    ],
    ...over,
  };
}

const page = (
  <CallDetailPage params={Promise.resolve({ slug: "acme", callId: "c1" })} />
);

function routes(call: unknown, over: Record<string, unknown> = {}) {
  return {
    "/v1/me": me(),
    "/v1/agents": [],
    "/v1/calls/c1": call,
    "/v1/calls/c1/callback": {
      eligible: false,
      reason: "This call was answered.",
      rule: null,
    },
    ...over,
  };
}

const RAW_PATH = "/v1/calls/c1/transcript/raw";

describe("the call detail screen", () => {
  it("renders the redacted transcript, and never asks for the raw one on its own", async () => {
    const { calls } = await renderClientPage(page, routes(detail()));

    expect(await screen.findByText("My number is [redacted].")).toBeTruthy();
    // The unredacted endpoint writes an audit_log row on every read. A screen that
    // reaches for it unprompted records a person as having looked at personal data
    // they never asked to see, and hands it to them besides.
    expect(calls.some((c) => c.path === RAW_PATH)).toBe(false);
    // And the reader is TOLD which view they are on — hard rule 5 is invisible
    // otherwise, and an odd-looking line reads as the agent mishearing.
    expect(
      screen.getByText("Personal details are hidden here."),
    ).toBeTruthy();
  });

  it("flags a captured field for review without leaking the value (P4)", async () => {
    await renderClientPage(
      page,
      routes(
        detail({
          extraction: { callback_number: "1234567890" },
          captured: [
            {
              key: "callback_number",
              label: "Callback number",
              type: "text",
              core: false,
              current: true,
              source: "call",
              value: "1234567890",
            },
          ],
          extraction_needs_review: {
            callback_number: "This doesn't look like an Indian mobile number. Check it before you call.",
          },
        }),
      ),
    );

    // The value still shows (it is usable), with the amber advisory beneath it — and the
    // reason sits under the field's label, never naming a digit of the number (hard rule 6).
    expect(await screen.findByText("1234567890")).toBeTruthy();
    const note = screen.getByText(/doesn't look like an Indian mobile number/);
    expect(note.textContent).not.toMatch(/1234567890/);
  });

  it("links to the Inbound line the call came in on (D-1006)", async () => {
    await renderClientPage(page, routes(detail({ inbound_line: { id: "line-1", name: "Front desk" } })));
    const link = await screen.findByRole("link", { name: "Inbound line: Front desk" });
    expect(link.getAttribute("href")).toBe("/c/acme/inbound/line-1");
  });

  it("shows no review note for a clean extraction", async () => {
    await renderClientPage(page, routes(detail()));
    expect(await screen.findByText("Ravi")).toBeTruthy();
    expect(screen.queryByText(/check it before dialling/)).toBeNull();
  });

  it("prints the caller's number and never puts it in a link", async () => {
    const { container } = await renderClientPage(
      page,
      routes(detail({ caller_e164: "+919876543210" })),
    );

    // WAS `not.toContain(RAW_NUMBER)`. D-436: this is the screen a callback starts
    // from. `RAW_NUMBER` keeps its meaning further down, where it is a number the
    // caller SPOKE inside the transcript — that one is still gated on `calls:read_raw`.
    // Printed grouped for reading (`formatPhone`); the E.164 form stays the value.
    expect(await screen.findByText("+91 98765 43210")).toBeTruthy();
    for (const link of Array.from(container.querySelectorAll("a"))) {
      expect(link.getAttribute("href") ?? "").not.toMatch(/\d{10}/);
    }
  });

  it("refuses out loud when the call cannot be read, instead of showing an empty transcript", async () => {
    const { container } = await renderClientPage(
      page,
      routes(problem(503, { title: "Service unavailable", retryable: true })),
    );

    expect(await screen.findByRole("alert")).toBeTruthy();
    // The sentence this screen must never print over a failure.
    expect(container.textContent).not.toContain("No transcript yet");
    expect(container.textContent).not.toContain("Transcripts arrive");
  });

  it("refuses the raw-transcript control to a session without calls:read_raw, before the click", async () => {
    const { calls } = await renderClientPage(
      page,
      routes(detail(), { "/v1/me": STAFF }),
    );

    const button = await screen.findByRole("button", {
      name: /full transcript/i,
    });
    expect((button as HTMLButtonElement).disabled).toBe(true);
    expect(
      screen.getAllByTitle(
        "Only an account owner can open the full transcript.",
      ).length,
    ).toBeGreaterThan(0);

    // Disabled is not enough on its own — clicking a disabled button is a no-op in a
    // browser, but the assertion that matters is that no code path fires the request.
    fireEvent.click(button);
    expect(calls.some((c) => c.path === RAW_PATH)).toBe(false);
  });

  it("prints the raw-transcript refusal at PHONE WIDTH, not only in a tooltip", async () => {
    // UX-DOCTRINE §8.6: the phone IS the design target. The sentence lived in a
    // `hidden … sm:inline` span, so the reader this console is built for — a
    // small-business owner on a mid-range Android — met a greyed control with nothing
    // beside it, and could not reach the `title` either: a disabled `<button>` takes no
    // focus, and a touch screen fires no hover. The assertion above this one pinned the
    // `title` attribute, which is exactly why the visible half went unnoticed for so
    // long, so this one is deliberately about TEXT IN THE DOCUMENT and about the classes
    // that decide whether a human sees it.
    const { container } = await renderClientPage(
      page,
      routes(detail(), { "/v1/me": STAFF }),
    );

    const reason = "Only an account owner can open the full transcript.";
    const shown = await screen.findByText(reason);
    expect(shown).toBeTruthy();
    // Nothing on the path from the sentence to the card may hide it below a breakpoint.
    for (
      let node: HTMLElement | null = shown;
      node !== null;
      node = node.parentElement
    ) {
      expect(node.className.toString()).not.toMatch(
        /(^|\s)(hidden|sm:inline|sm:block)(\s|$)/,
      );
    }
    // Exactly once: two spellings of one sentence in one card is the §5 defect.
    expect((container.textContent ?? "").split(reason).length - 1).toBe(1);
  });

  it("keeps the redacted turns on screen when the raw transcript is refused", async () => {
    const { container } = await renderClientPage(
      page,
      routes(detail(), { [RAW_PATH]: problem(403, { title: "Forbidden" }) }),
    );

    fireEvent.click(
      await screen.findByRole("button", { name: /show full transcript/i }),
    );

    expect(await screen.findByRole("alert")).toBeTruthy();
    // The transcript did NOT blank out, and it did not silently upgrade either.
    expect(container.textContent).toContain("My number is [redacted].");
    expect(container.textContent).toContain("Personal details are hidden here.");
  });

  it("says the full transcript includes personal details, once it is open", async () => {
    // `redacted: false` — this IS the raw view, and the field is REQUIRED on
    // `TranscriptTurnOut`. It was missing here, and the `as unknown as Partial<CallDetail>`
    // that used to sit on this literal is what kept the compiler from saying so; the turn
    // eleven lines above spells the same shape correctly (tests/wireFixtureGuard.test.ts).
    const raw = detail({
      transcript: [
        {
          idx: 0,
          speaker: "agent",
          start_approximate: false, likely_cut_off: false,
          text: "Namaskaram, this is an AI assistant.",
          redacted: false,
        },
        {
          idx: 1,
          speaker: "caller",
          start_approximate: false, likely_cut_off: false,
          text: `My number is ${RAW_NUMBER}.`,
          redacted: false,
        },
      ],
    });
    const { container } = await renderClientPage(
      page,
      routes(detail(), { [RAW_PATH]: raw }),
    );

    fireEvent.click(
      await screen.findByRole("button", { name: /show full transcript/i }),
    );

    expect(await screen.findByText(`My number is ${RAW_NUMBER}.`)).toBeTruthy();
    // The raw view says what it holds.
    expect(container.textContent).toContain("Personal details included.");
    expect(container.textContent).not.toContain("Personal details are hidden here.");
  });

  /**
   * ONE OPENING, ONE REQUEST, ONE AUDIT ROW — the compliance invariant behind this
   * screen, not a caching preference.
   *
   * `/v1/calls/{id}/transcript/raw` writes an `audit_log` row in the same transaction as
   * the read, and hard rule 5 / SURFACES §3.1 exist so that "who opened this transcript"
   * is answerable. The read used to be a `useQuery` with `staleTime: Infinity`, which
   * made the SECOND opening free: the unredacted text came back out of the cache with no
   * network call, so the trail recorded the first read and under-reported every one
   * after it. That is the exact question a DPDP enquiry asks.
   *
   * These two tests count REQUESTS at the network seam — the only place the audit row is
   * observable from the browser — rather than asserting the hook's shape. They fail
   * against the `useQuery` version and pass against the mutation, which is what makes
   * them a guard rather than a restatement.
   */
  it("mints a second request, and so a second audit row, on a second opening", async () => {
    const raw = detail({
      transcript: [
        {
          idx: 0,
          speaker: "caller",
          start_approximate: false, likely_cut_off: false,
          text: `My number is ${RAW_NUMBER}.`,
          redacted: false,
        },
      ],
    });
    const { calls } = await renderClientPage(
      page,
      routes(detail(), { [RAW_PATH]: raw }),
    );

    const button = await screen.findByRole("button", {
      name: /show full transcript/i,
    });
    fireEvent.click(button);
    expect(await screen.findByText(`My number is ${RAW_NUMBER}.`)).toBeTruthy();
    expect(calls.filter((c) => c.path === RAW_PATH).length).toBe(1);

    // Hide. The unredacted turns must LEAVE, not be parked where the next press can
    // read them back without asking the server.
    fireEvent.click(
      await screen.findByRole("button", { name: /hide full transcript/i }),
    );
    expect(screen.queryByText(`My number is ${RAW_NUMBER}.`)).toBeNull();

    // Show again — a deliberate re-open, which is a read of personal data and must be
    // recorded as one.
    fireEvent.click(
      await screen.findByRole("button", { name: /show full transcript/i }),
    );
    expect(await screen.findByText(`My number is ${RAW_NUMBER}.`)).toBeTruthy();
    expect(calls.filter((c) => c.path === RAW_PATH).length).toBe(2);
  });

  it("asks again after leaving the call and coming back", async () => {
    // The same defect through the other door: a query entry survives an unmount for
    // `gcTime` (5 minutes by default), so returning to a call inside that window replayed
    // the unredacted transcript with no request and no row.
    //
    // ONE `QueryClient` ACROSS BOTH MOUNTS is what makes this test able to fail. The app
    // has exactly one per shell mount and navigating between calls keeps it; a second
    // `renderClientPage` with its own client has no cache to restore from, so the same
    // assertions would pass against the broken version and prove nothing.
    const raw = detail({
      transcript: [
        {
          idx: 0,
          speaker: "caller",
          start_approximate: false, likely_cut_off: false,
          text: `My number is ${RAW_NUMBER}.`,
          redacted: false,
        },
      ],
    });
    const client = new QueryClient({
      defaultOptions: {
        queries: { retry: false },
        mutations: { retry: false },
      },
    });

    const first = await renderClientPage(
      page,
      routes(detail(), { [RAW_PATH]: raw }),
      "acme",
      client,
    );
    fireEvent.click(
      await screen.findByRole("button", { name: /show full transcript/i }),
    );
    expect(await screen.findByText(`My number is ${RAW_NUMBER}.`)).toBeTruthy();
    expect(first.calls.filter((c) => c.path === RAW_PATH).length).toBe(1);

    first.unmount();

    const second = await renderClientPage(
      page,
      routes(detail(), { [RAW_PATH]: raw }),
      "acme",
      client,
    );
    // Nothing unredacted is on screen, and nothing was asked for, before the reader asks.
    await screen.findByText("My number is [redacted].");
    expect(screen.queryByText(`My number is ${RAW_NUMBER}.`)).toBeNull();
    expect(second.calls.filter((c) => c.path === RAW_PATH).length).toBe(0);

    fireEvent.click(
      await screen.findByRole("button", { name: /show full transcript/i }),
    );
    expect(await screen.findByText(`My number is ${RAW_NUMBER}.`)).toBeTruthy();
    expect(second.calls.filter((c) => c.path === RAW_PATH).length).toBe(1);
  });

  it("does not offer a recording this call does not have, and never links the engine's copy", async () => {
    const { container, calls } = await renderClientPage(
      page,
      routes(detail({ has_recording: false })),
    );

    await screen.findByText("My number is [redacted].");
    expect(screen.queryByRole("button", { name: /listen/i })).toBeNull();
    expect(calls.some((c) => c.path.endsWith("/recording"))).toBe(false);
    // Nothing on this screen may point at the vendor (hard rule 2 + §4 residency): our
    // presigned copy is the only audio a client is ever handed.
    expect(container.innerHTML).not.toContain("bolna");
  });

  it("says plainly that a call forwarded to the business's phone has no recording", async () => {
    const { container } = await renderClientPage(
      page,
      routes(detail({ has_recording: false, forwarded_to_phone: true })),
    );

    expect(await screen.findByText("Put through to your phone. Not recorded.")).toBeTruthy();
    expect(container.innerHTML.toLowerCase()).not.toContain("thinnest");
  });

  it("shows the server's sentence for a call that was waiting and never rang", async () => {
    const reason = "This call was waiting to be placed and could not be made.";
    await renderClientPage(page, routes(detail({ status: "failed", not_placed_reason: reason })));

    expect(await screen.findByText(reason)).toBeTruthy();
  });

  it("fetches the presigned recording link on the click, not with the page", async () => {
    const { container, calls } = await renderClientPage(
      page,
      routes(detail({ has_recording: true }), {
        "/v1/calls/c1/recording": {
          url: "https://cdn.example.test/rec.mp3?sig=abc",
          expires_in_s: 600,
          duration_s: 300,
        },
      }),
    );

    const listen = await screen.findByRole("button", {
      name: /listen to this call/i,
    });
    // Minting a signed URL burns its clock and writes an audit row for a listen that
    // never happened, so it must not be a page-load side effect.
    expect(calls.some((c) => c.path === "/v1/calls/c1/recording")).toBe(false);

    fireEvent.click(listen);
    // The player, not the browser's default element. The old assertion here read
    // "stops working in about 10 minutes" — a sentence that told the listener their
    // link would die and left them to do something about it. The link is now sized to
    // the audio and refreshed on expiry, so the sentence it replaces says that.
    expect(
      await screen.findByText("Private to this page."),
    ).toBeTruthy();
    // In an <audio>, not an <a href>: a signed URL in a link is a credential handed to
    // history and to the next page's referrer.
    expect(container.querySelector("audio")?.getAttribute("src")).toContain(
      "rec.mp3",
    );
    for (const link of Array.from(container.querySelectorAll("a"))) {
      expect(link.getAttribute("href") ?? "").not.toContain("sig=");
    }
  });

  it("keeps a missing disclosure answer apart from a disclosure that was not played", async () => {
    const unknown = await renderClientPage(
      page,
      routes(detail({ disclosure_played: null })),
    );
    await screen.findByText("My number is [redacted].");
    // `null` is "the pipeline never recorded an answer", NOT "no". Telling an owner
    // their call was non-compliant on a null sends them to fix what was never broken.
    expect(unknown.container.textContent).not.toContain(
      "The AI notice did not play",
    );
    unknown.unmount();

    await renderClientPage(page, routes(detail({ disclosure_played: false })));
    expect(
      await screen.findByText("The AI notice did not play"),
    ).toBeTruthy();
  });

  it("prints a speaker it has never heard of rather than dropping the turn", async () => {
    const { container } = await renderClientPage(
      page,
      // DELIBERATELY OFF-CONTRACT: `TranscriptTurnOut.speaker` is the closed union
      // `"agent" | "caller"`, and a speaker outside it is the whole premise of this test.
      // So the payload is handed to the route map as the `unknown` it is, rather than
      // asserted into a union that does not contain it — an assertion here would keep
      // compiling on the day somebody removed a speaker from the union for real, which is
      // exactly the change this test exists to survive (tests/wireFixtureGuard.test.ts).
      routes({
        ...detail(),
        transcript: [
          {
            idx: 0,
            speaker: "constructor",
            text: "A line nobody may lose.",
            redacted: true,
          },
        ],
      }),
    );

    // `lookup`, not `SPEAKERS[turn.speaker]`: a wire value naming an Object.prototype
    // member resolves to the `Object` function, which `??` does not treat as missing
    // (src/lib/lookup.ts). Fails VISIBLE — the line and its unfamiliar speaker.
    expect(await screen.findByText("A line nobody may lose.")).toBeTruthy();
    expect(container.textContent).toContain("constructor");
  });
});

/**
 * The follow-up card, and the silence it used to fall into.
 *
 * `{eligibility.data && <Card title="Follow up">…}` — and `eligibility.data` is undefined
 * while `/v1/calls/{id}/callback` is in flight AND after it fails. So a 503 on that read
 * deleted the entire card: no button, no reason, nothing to retry. The card's own comment
 * says it is rendered "whenever the API has an opinion — disabled WITH the reason rather
 * than hidden, so 'why can't I follow this up?' is answered on screen", which is exactly
 * what the missing branch stopped it doing.
 */
describe("the follow-up action when the eligibility read did not answer", () => {
  it("refuses in place, rather than deleting itself, on a failed read", async () => {
    const { container } = await renderClientPage(
      page,
      routes(detail(), {
        "/v1/calls/c1/callback": problem(503, {
          title: "Service unavailable",
          retryable: true,
        }),
      }),
    );

    // PRESENT, not merely "the button is gone" — an empty screen satisfies that too.
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Service unavailable");
    expect(container.textContent).toContain(
      "Can't call back until this loads.",
    );
    // And the action is not offered on a check that never landed.
    expect(
      screen.queryByRole("button", { name: /call back now/i }),
    ).toBeNull();
  });

  it("states the server's reason in place of the action when it answered no", async () => {
    // The premise: without this, the test above passes on a screen with no action at all.
    const { container } = await renderClientPage(page, routes(detail()));

    expect(await screen.findByText("This call was answered.")).toBeTruthy();
    // A refusal by eligibility is a sentence, not a dead button under it.
    expect(screen.queryByRole("button", { name: /call back now/i })).toBeNull();
    expect(container.textContent).not.toContain(
      "Can't call back until this loads.",
    );
  });
});

/**
 * A CALL THAT IS STILL GOING. The screen marks it live, and only while its status is
 * `in_progress`.
 */
describe("a call in progress", () => {
  it("shows the live panel for a call that is still going", async () => {
    await renderClientPage(
      page,
      routes(detail({ status: "in_progress", summary: null, outcome_tag: null, transcript: [] })),
    );
    expect(await screen.findByRole("heading", { name: /^Live call/ })).toBeTruthy();
  });

  it("shows no live panel for a call that has ended", async () => {
    await renderClientPage(page, routes(detail()));
    await screen.findByText("My number is [redacted].");
    expect(screen.queryByRole("heading", { name: /^Live call/ })).toBeNull();
  });
});

describe("what went wrong on this call (D-949)", () => {
  it("is not shown when the call had no mistakes", async () => {
    await renderClientPage(page, routes(detail()));
    await screen.findByText("My number is [redacted].");
    expect(screen.queryByRole("heading", { name: "What went wrong on this call" })).toBeNull();
  });

  it("lists each mistake as ours to fix, and jumps to the line it happened on", async () => {
    await renderClientPage(
      page,
      routes(
        detail({
          mistakes: [
            { kind: "said_again", label: "Said the same line again", instead: "Ask once in other words.", turn_idx: 0, fix: "told" },
            { kind: "wrong_language", label: "Answered in a different language from the caller", instead: "Reply in the caller's language.", turn_idx: 7, fix: "told" },
          ],
        }),
      ),
    );
    const list = await screen.findByRole("list", { name: "What went wrong on this call" });
    expect(list.textContent).toContain("Said the same line again");
    // How the agent speaks is said once for the card, never beside each row (D-1091).
    expect(list.textContent).not.toContain("Our team has been told");
    expect(screen.getAllByText("Our team is fixing how the agent speaks.")).toHaveLength(1);
    // The advice is for us, not the owner: the call card never shows it.
    expect(list.textContent).not.toContain("Ask once in other words.");
    // Turn 7 is not in this transcript, so only the first row can jump.
    const jumps = screen.getAllByRole("button", { name: /^Show where it happened/ });
    expect(jumps).toHaveLength(1);
    const line = document.querySelector<HTMLElement>('[data-turn="0"]');
    expect(line).not.toBeNull();
    fireEvent.click(jumps[0]!);
    expect(document.activeElement).toBe(line);
  });

  it("says the script was fixed, or is being fixed, where Pip repaired what caused it", async () => {
    await renderClientPage(
      page,
      routes(
        detail({
          mistakes: [
            { kind: "same_opening", label: "Began reply after reply with the same words", instead: "", turn_idx: 0, fix: "repaired" },
            { kind: "same_closing", label: "Ended reply after reply with the same words", instead: "", turn_idx: 1, fix: "repairing" },
          ],
        }),
      ),
    );
    const list = await screen.findByRole("list", { name: "What went wrong on this call" });
    expect(list.textContent).toContain("Fixed in your script");
    expect(list.textContent).toContain("Fixing it in your script");
    expect(list.textContent).not.toContain("Our team has been told");
    expect(screen.queryByText("Our team is fixing how the agent speaks.")).toBeNull();
  });

  it("shows the few that matter with Fix in script, and the rest behind Show all (D-1091)", async () => {
    const speech = (kind: string, label: string, turn: number) => ({
      kind,
      label,
      instead: "",
      turn_idx: turn,
      fix: "told" as const,
    });
    await renderClientPage(
      page,
      routes(
        detail({
          // The server's order: the owner's fix first, then the most serious and frequent.
          mistakes: [
            { kind: "brackets", label: "Read out something in brackets", instead: "", turn_idx: 0, fix: "in_script" },
            speech("several_actions", "Gave several things to do in one turn", 1),
            speech("too_long", "Said too much in one turn", 2),
            speech("formal_words", "Used textbook words", 3),
            speech("same_opening", "Began reply after reply with the same words", 4),
          ],
          mistakes_shown: 3,
          mistakes_script: { kind: "campaign", id: "camp-1", name: "App set-up" },
        }),
      ),
    );
    const list = await screen.findByRole("list", { name: "What went wrong on this call" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(3);
    const fix = within(list).getByRole("button", { name: /^Fix in script/ });
    expect(fix.getAttribute("title")).toBe(
      'Fix the script of my campaign "App set-up": on a call the agent read out something in brackets. ' +
        "Change the line that causes it.",
    );
    expect(within(list).getAllByRole("button", { name: /^Fix in script/ })).toHaveLength(1);
    expect(screen.getAllByText("Our team is fixing how the agent speaks.")).toHaveLength(1);
    const all = screen.getByRole("button", { name: "Show all 5" });
    fireEvent.click(all);
    expect(within(list).getAllByRole("listitem")).toHaveLength(5);
    expect(screen.getByRole("button", { name: "Show fewer" }).getAttribute("aria-expanded")).toBe("true");
  });
});

describe("the call screen's layout and robustness", () => {
  it("keeps the conversation readable when the API is older than the web (L3-06)", async () => {
    // A deploy where the API has not yet learned these fields: the screen used to fall to
    // "This screen stopped" on `unclear_fields.map`.
    const old: Partial<CallDetail> = detail({ extraction_valid: false });
    delete old.unclear_fields;
    delete old.moments;
    delete old.mistakes;
    await renderClientPage(page, routes(old));
    expect(await screen.findByText("My number is [redacted].")).toBeTruthy();
    expect(screen.getByText("What they told you")).toBeTruthy();
  });

  it("names the card that failed by its own title, not a neighbour's", async () => {
    // A reading the web cannot draw (an API older than it, sending no objections): the
    // boundary's line said "How the call went could not be shown", which is the title of
    // the quality card beside it, while the card that failed is "What it came to".
    const broken = { outcome: "interested", no_reason: null, next_step: null };
    const errors = console.error;
    console.error = () => {};
    try {
      await renderClientPage(page, routes({ ...detail(), insights: broken }));
      expect(await screen.findByText("What it came to could not be shown. Reload the page to try again.")).toBeTruthy();
      expect(screen.queryByText(/How the call went could not be shown/)).toBeNull();
    } finally {
      console.error = errors;
    }
  });

  it("gives the conversation its own scrolling panel beside the facts, in reading order (F-3)", async () => {
    const { container } = await renderClientPage(page, routes(detail()));
    await screen.findByText("My number is [redacted].");
    const panel = screen.getByRole("region", { name: "Conversation" });
    // Its own scroll, held in view, from the page's wide breakpoint only: a phone keeps
    // one page with no scroll inside a scroll.
    expect(panel.className).toContain("page-lg:sticky");
    expect(panel.className).toContain("page-lg:overflow-y-auto");
    expect(panel.className).toContain("page-lg:overscroll-contain");
    expect(panel.className).not.toMatch(/(^|\s)overflow-y-auto/);
    expect(panel.tabIndex).toBe(0);
    // Reading order is unchanged: the verdict and captured details, then the conversation,
    // then the rest.
    const order = [...container.querySelectorAll("h2")].map((h) => h.textContent);
    const at = (title: string) => order.findIndex((t) => t?.startsWith(title));
    expect(at("What they told you")).toBeGreaterThan(-1);
    expect(at("What they told you")).toBeLessThan(at("Conversation"));
  });
});

describe("a poll that fails after the call has arrived", () => {
  it("keeps the call on screen under the notice, so a recording being played is not unmounted", async () => {
    const table: Record<string, unknown> = routes(detail());
    const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    await renderClientPage(page, table, "acme", client);
    expect(await screen.findByText("My number is [redacted].")).toBeTruthy();

    table["/v1/calls/c1"] = problem(503, { title: "Service unavailable" });
    await act(async () => {
      await client.refetchQueries({ queryKey: ["call"] });
    });

    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getByText("My number is [redacted].")).toBeTruthy();
  });
});
