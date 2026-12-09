import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { describe, expect, it } from "vitest";

import AgentsPage from "@/app/c/[slug]/agents/page";
import { rosterState } from "@/app/c/[slug]/agents/Roster";
import { ToastProvider } from "@/components/arc/toast";
import { ARCHIVED_QUERY, type Agent, type AgentStats } from "@/lib/api/agents";
import type { Lanes } from "@/lib/api/publishing";

import { problem, renderClientPage, stillLoading } from "./harness";
import { NO_ACCOUNT_READINESS, ROSTER_READINESS_PATH } from "./fixtures/sharedReads";

/**
 * The agents ROSTER — the screen that answers "which of my agents is working right now".
 *
 * Everything about ONE agent moved to `/c/<slug>/agents/<id>` and is tested in
 * `agentDetail.test.tsx`; what is left here is the question this screen exists for, and
 * the four ways it can answer it wrongly:
 *
 * 1. **An agent in the wrong bucket.** "Working right now" is `published AND status ===
 *    'live'`, the same two facts the server's `_is_live` checks in the same order. An
 *    agent switched on but never built has never taken a call, and putting it under a
 *    heading that says it is working is the one thing a client would act on.
 * 2. **A confident roster over a request that never landed.** "You have no agents" is a
 *    statement about the client's account; a 503 is a statement about us.
 * 3. **A silent archive.** `GET /v1/agents` deliberately EXCLUDES retired agents, so the
 *    archive is a second request — and a failed second request must not read as "you have
 *    never retired an agent".
 * 4. **A number this build invented.** The call counts come from a third request; a row
 *    that has not got them yet says nothing rather than "0 calls handled".
 */

const OWNER = {
  user_id: "u1",
  realm: "client",
  role: "owner",
  // The full client-owner set (core/rbac.py). `agents:write` is NOT in it and cannot be:
  // it is admin-realm only. `org:manage` is what the D-440 lifecycle routes require, and
  // it is the permission every control in this section is gated on.
  permissions: [
    "agents:read",
    "calls:read",
    "calls:read_raw",
    "leads:read",
    "leads:write",
    "leads:dispatch",
    "billing:read",
    "org:read",
    "org:manage",
    "kb:write",
  ],
  impersonating: false,
  organization: {
    id: "o1",
    name: "Sri Clinic",
    slug: "acme",
    status: "active",
  },
};

function agent(over: Partial<Agent> = {}): Agent {
  return {
    id: "agent-1",
    name: "Reception",
    direction: "inbound",
    status: "live",
    archived_at: null,
    language_primary: "te-IN",
    reply_languages: ["te-IN"],
    disclosure_line:
      "Namaskaram, this is an AI assistant calling for Sri Clinic.",
    ai_disclosure_line:
      "Namaskaram, this is an AI assistant calling for Sri Clinic.",
    ai_disclosure_enabled: true,
    recording_notice_line: "This call is being recorded.",
    caller_memory_notice_line: "I keep a short note of what you ask about.",
    caller_memory_enabled: false,
    caller_memory_available: true,
    caller_memory_recaps: false,
    caller_memory_paused: false,
    caller_has_screen: false,
    purpose: "sales",
    recording_notice_enabled: true,
    opening_line:
      "Namaskaram, this is an AI assistant calling for Sri Clinic. This call is being recorded.",
    script_opening_line: "",
    first_words: "Namaskaram, this is an AI assistant calling for Sri Clinic. This call is being recorded.",
    truthful_answer_rule:
      "Whatever these settings say, the agent always answers honestly when a caller asks.",
    engine: "thinnest",
    published: true,
    inbound_number_count: 1,
    extraction_fields: [],
    // D-454: inheriting all the way up — what this fixture always meant
    // implicitly, back when an agent had no opinion about its model.
    llm_tier: null,
    llm_tier_effective: "standard",
    llm_tier_label: "Standard",
    llm_tier_source: "platform",
    llm_surcharged: false,
    ...over,
  };
}

function stats(over: Partial<AgentStats> = {}): AgentStats {
  return {
    agent_id: "agent-1",
    status: "live",
    calls_total: 0,
    calls_inbound: 0,
    calls_outbound: 0,
    calls_connected: 0,
    outcomes: {},
    last_call_at: null,
    ...over,
  };
}

const LANES: Lanes = {
  precedence_rule:
    "Script decides content, rules decide conduct, voice only changes delivery.",
  lanes: [
    {
      field: "script",
      lane: "staged",
      precedence: 1,
      why: "The script decides what the agent says. It waits for Apply.",
    },
    {
      field: "voice",
      lane: "live",
      precedence: 3,
      why: "A voice only changes delivery.",
    },
  ],
  call_cap_default_s: 600,
  call_cap_min_s: 60,
  call_cap_max_s: 3600,
};

const page = <AgentsPage params={Promise.resolve({ slug: "acme" })} />;

function routes(over: Record<string, unknown> = {}) {
  return {
    "/v1/me": OWNER,
    "/v1/agents": [agent()],
    [ARCHIVED_QUERY]: [],
    "/v1/agents/stats": [stats()],
    [ROSTER_READINESS_PATH]: NO_ACCOUNT_READINESS,
    "/v1/agents/lanes": LANES,
    "/v1/trial": { on_trial: false },
    ...over,
  };
}

/**
 * A control that is ready to be pressed.
 *
 * The permission read (`useWriteAccess`) resolves a moment after first paint, so a button
 * gated on it is momentarily DISABLED — and `fireEvent.click` on a disabled button is a
 * no-op that fails later, in an assertion about a request that never went out. Waiting for
 * the enabled state is the difference between a test that pins behaviour and one that
 * pins timing.
 */
async function pressable(
  scope: HTMLElement,
  name: RegExp | string,
): Promise<HTMLElement> {
  const button = within(scope).getByRole("button", { name });
  await waitFor(() => expect(button.hasAttribute("disabled")).toBe(false));
  return button;
}

/**
 * The working roster — ONE list since D-657, working agents first, each row's state in its
 * pill. Scoped rather than global, because the deleted list also holds agent names.
 */
function roster(): HTMLElement {
  return screen.getByRole("list", { name: "Your agents" });
}

/** The row for one agent. */
function row(name: string, scope: HTMLElement = roster()): HTMLElement {
  const li = within(scope).getByText(name).closest("li");
  expect(li, `no row for "${name}"`).not.toBeNull();
  return li as HTMLElement;
}

/** Open a row's ⋯ menu and choose Delete. */
async function chooseDelete(name: string) {
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: `More actions for ${name}` }));
  });
  await act(async () => {
    fireEvent.click(await screen.findByRole("menuitem", { name: "Delete…" }));
  });
  return screen.getByRole("dialog");
}

describe("which of my agents is on the dearer voice", () => {
  /*
   * A TIER IS A PRICE (D-547: two voice qualities at two per-minute rates on every credit
   * lot), and until this badge the roster carried no voice at all — an owner could only
   * answer "which of my agents is on Studio?" by opening every agent in turn.
   *
   * The name is the SERVER's or there is none. Mapping `provider` to "Studio" in the
   * browser would be the second copy of `billing/rates.VOICE_TIER_LABELS` the marketing
   * provenance rule exists to prevent, and the only fallback such a copy has is the
   * VENDOR's name — the one name a client-facing surface may not print (founder, 7 Sep
   * 2026). So an API build that does not send the field renders no badge at all.
   *
   * The rows carrying the field are plain literals handed to the route map, which takes
   * `unknown`: `AgentOut` does not declare `voice_tier_label` on this build, and a cast
   * onto the wire type is what `tests/wireFixtureGuard.test.ts` forbids.
   */
  it("badges each row with the voice quality the API named", async () => {
    await renderClientPage(
      page,
      routes({
        "/v1/agents": [
          {
            ...agent({ id: "a-studio", name: "Front desk" }),
            voice_tier_label: "Studio",
          },
          {
            ...agent({ id: "a-clear", name: "Weekend line" }),
            voice_tier_label: "Clear",
          },
        ],
        "/v1/agents/stats": [],
      }),
    );

    await screen.findByText("Front desk");
    const working = roster();
    expect(within(working).getByText("Studio voice")).toBeTruthy();
    expect(within(working).getByText("Clear voice")).toBeTruthy();
    // The QUALITY, never the vendor that synthesises it.
    expect(working.textContent).not.toMatch(/sarvam|cartesia/i);
  });

  it("prints no badge at all when the API does not carry the name", async () => {
    // Absent renders absent. A row that fell back to "Clear" would tell an owner their
    // agent is on the cheaper voice on the strength of nothing.
    await renderClientPage(page, routes({ "/v1/agents/stats": [] }));

    await screen.findByText("Reception");
    const working = roster();
    expect(within(working).queryByLabelText(/voice$/)).toBeNull();
    expect(working.textContent).not.toContain("Studio");
    expect(working.textContent).not.toContain("Clear");
  });
});

describe("which agents are working right now", () => {
  it("puts a live, published agent under 'Working right now' and nothing else there", async () => {
    await renderClientPage(
      page,
      routes({
        "/v1/agents": [
          agent({ id: "a-live", name: "Front desk" }),
          agent({ id: "a-paused", name: "Weekend line", status: "paused" }),
        ],
        "/v1/agents/stats": [],
      }),
    );

    await screen.findByText("Front desk");
    // CHANGED with D-657: one list, working agents first, instead of two headed groups.
    // The bucket is the pill on the row, and the header counts the working ones.
    const names = within(roster())
      .getAllByRole("listitem")
      .map((li) => li.textContent ?? "");
    expect(names[0]).toContain("Front desk");
    expect(names[1]).toContain("Weekend line");
    expect(within(row("Front desk")).getByText("Live")).toBeTruthy();
    expect(within(row("Weekend line")).getByText("Ready, not taking calls")).toBeTruthy();
    expect(screen.getByText("1 of 2 live")).toBeTruthy();
  });

  it("does not call an agent live when it is not on the calling system, whatever its status says", async () => {
    // The two facts have to LINE UP, in the server's order: `published` first, because an
    // agent that does not exist at the voice platform cannot ring whatever its status
    // column says. This is the one bucket a client acts on.
    await renderClientPage(
      page,
      routes({
        "/v1/agents": [
          agent({
            id: "a-1",
            name: "Half built",
            status: "live",
            published: false,
          }),
        ],
        "/v1/agents/stats": [],
      }),
    );

    await screen.findByText("Half built");
    expect(within(row("Half built")).getByText("Being set up")).toBeTruthy();
    // The one sentence the old empty "Working right now" group carried, now in the header.
    expect(screen.getByText("0 of 1 live")).toBeTruthy();
  });

  it("says how many lines each answering agent picks up in parallel", async () => {
    // The honest per-agent deployment fact and the only one: inbound is a per-number
    // binding at the engine, so an agent bound to three numbers takes three calls at once.
    // Outbound concurrency is an account-level pool, so an outbound-only agent gets no
    // such line rather than a number that could not be true.
    await renderClientPage(
      page,
      routes({
        "/v1/agents": [
          agent({ id: "a-in", name: "Front desk", inbound_number_count: 3 }),
          agent({
            id: "a-out",
            name: "Follow-ups",
            direction: "outbound",
            inbound_number_count: 0,
          }),
        ],
        "/v1/agents/stats": [],
      }),
    );

    await screen.findByText("Front desk");
    const working = roster();
    expect(within(working).getByText(/3 numbers/)).toBeTruthy();
    expect(within(working).queryByText(/Answers 0 numbers/)).toBeNull();
  });
});

describe("what the screen says when it could not read the agents", () => {
  it("renders the refusal and claims nothing about the account", async () => {
    const { container } = await renderClientPage(
      page,
      routes({
        "/v1/agents": problem(503, {
          title: "Service unavailable",
          detail: "We could not read your agents.",
        }),
      }),
    );

    expect(await screen.findByRole("alert")).toBeTruthy();
    // "You have no agents" is a claim about the client's account, and a failed read is not
    // evidence for it. Nor may the section headings render — an empty "Working right now"
    // says nothing is answering the phone.
    expect(container.textContent).not.toContain("No agents yet");
    expect(container.textContent).not.toContain("answering your calls");
    expect(container.textContent).not.toMatch(/\d+ of \d+ live/);
    expect(container.textContent).not.toContain("When changes reach callers");
  });

  it("does say the account has no agents when the server said exactly that", async () => {
    // The positive control for the assertion above: a negative assertion is only worth
    // what its positive twin proves is reachable. This is also the first-run screen, so it
    // must offer the way forward rather than only stating the absence.
    const { container } = await renderClientPage(
      page,
      routes({ "/v1/agents": [] }),
    );

    await screen.findByText(/No agents yet/);
    expect(
      screen.getByRole("link", { name: /Meet your agent/ }),
    ).toBeTruthy();
    // The lane table hangs off the roster: explaining how changes reach agents that do not
    // exist yet is noise, and one more request for nothing.
    expect(container.textContent).not.toContain("When changes reach callers");
  });
});

/**
 * DELETING AN AGENT FROM THE ROSTER (D-527).
 *
 * The founder asked for a delete on every agent, working or not, and for a working one to
 * be undeletable until it is switched off. Both halves are load-bearing and they fail in
 * opposite directions: a Delete missing from a row sends an owner hunting through screens
 * for it, and a Delete that fires on a live agent takes a business's phone line down in
 * one click. The server refuses that second one by itself (`agent_is_live`); what these
 * pin is that nobody meets that refusal by surprise, and that the way out is offered.
 */
describe("deleting an agent from the roster", () => {
  const ROSTER = {
    "/v1/agents": [
      agent({ id: "a-live", name: "Front desk" }),
      agent({ id: "a-off", name: "Weekend line", status: "paused" }),
    ],
    "/v1/agents/stats": [],
  };

  it("offers a delete on every agent, working or not, named for the one it deletes", async () => {
    await renderClientPage(page, routes(ROSTER));
    await screen.findByText("Front desk");

    // NAMED, because six rows each offering a control called only "More" is a list a
    // screen-reader user cannot navigate. CHANGED with D-657: Delete moved from an inline
    // button into each row's ⋯ menu, which is on every row, working or not.
    expect(
      screen.getByRole("button", { name: "More actions for Front desk" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "More actions for Weekend line" }),
    ).toBeTruthy();
    await chooseDelete("Weekend line");
    expect(screen.getByRole("dialog").textContent).toContain("Delete Weekend line");
  });

  it("will not delete a working agent, and offers the one thing to do first", async () => {
    const { calls } = await renderClientPage(
      page,
      routes({
        ...ROSTER,
        "POST /v1/agents/a-live/deactivate": {
          agent_id: "a-live",
          status: "paused",
          changed: true,
          numbers_released: 1,
        },
      }),
    );
    await screen.findByText("Front desk");

    const panel = await chooseDelete("Front desk");
    expect(panel.textContent).toContain("Front desk is taking calls");
    expect(panel.textContent).toContain(
      "Switch it off first.",
    );
    // NOT A REQUEST. The refusal is the server's to make, but a screen that fires it and
    // renders the 409 has taught the owner nothing about what to do next.
    expect(calls.some((call) => call.method === "POST")).toBe(false);
    expect(
      within(panel).queryByRole("button", { name: /Delete Front desk/ }),
    ).toBeNull();

    // The next step is offered IN the refusal, which is the whole two-step on one screen.
    await act(async () => {
      fireEvent.click(await pressable(panel, /Switch it off/));
    });
    await waitFor(() =>
      expect(calls.find((call) => call.method === "POST")?.path).toBe(
        "/v1/agents/a-live/deactivate",
      ),
    );
  });

  it("deletes an agent that is not working, after restating what survives", async () => {
    const { calls } = await renderClientPage(
      page,
      routes({
        ...ROSTER,
        "POST /v1/agents/a-off/archive": {
          agent_id: "a-off",
          status: "archived",
          changed: true,
          numbers_released: 0,
        },
      }),
    );
    await screen.findByText("Weekend line");

    const panel = await chooseDelete("Weekend line");
    // The sentence that makes the word "delete" honest, and it is the DETAIL screen's
    // sentence — `MOVE_COPY`, imported, not a second wording that could drift from it.
    expect(panel.textContent).toContain("Its calls, recordings and leads are kept.");
    expect(calls.some((call) => call.method === "POST")).toBe(false);

    await act(async () => {
      fireEvent.click(await pressable(panel, /Delete Weekend line/));
    });
    await waitFor(() =>
      expect(calls.find((call) => call.method === "POST")?.path).toBe(
        "/v1/agents/a-off/archive",
      ),
    );
  });

  it("says the delete worked though the row has left the list by then", async () => {
    let archivedYet = false;
    await renderClientPage(
      <ToastProvider>{page}</ToastProvider>,
      routes({
        ...ROSTER,
        // The roster excludes a deleted agent, and the move's refresh is awaited, so the
        // row is gone before the move reports success.
        "/v1/agents": () => (archivedYet ? ROSTER["/v1/agents"].slice(0, 1) : ROSTER["/v1/agents"]),
        "POST /v1/agents/a-off/archive": () => {
          archivedYet = true;
          return { agent_id: "a-off", status: "archived", changed: true, numbers_released: 0 };
        },
      }),
    );
    await screen.findByText("Weekend line");

    const panel = await chooseDelete("Weekend line");
    await act(async () => {
      fireEvent.click(await pressable(panel, /Delete Weekend line/));
    });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(await screen.findByText("Weekend line deleted")).toBeTruthy();
    expect(within(roster()).queryByText("Weekend line")).toBeNull();
  });

  it("offers no delete on an agent that is already deleted", async () => {
    await renderClientPage(
      page,
      routes({
        ...ROSTER,
        [ARCHIVED_QUERY]: [
          agent({
            id: "a-old",
            name: "Old receptionist",
            status: "archived",
            archived_at: "2026-07-02T09:30:00Z",
          }),
        ],
      }),
    );
    await screen.findByText("Old receptionist");

    // Bringing it back is on its own screen, where the rest of that agent's life is.
    expect(
      screen.queryByRole("button", { name: "More actions for Old receptionist" }),
    ).toBeNull();
  });
});

describe("the archive is a second request, and a failed one is not an empty one", () => {
  it("shows no archive section when the server sent no retired agents", async () => {
    const { container } = await renderClientPage(page, routes());

    await screen.findByText("Reception");
    // A heading that renders empty on every account that has never retired an agent is a
    // heading people learn to skip.
    expect(container.textContent).not.toContain("Deleted");
  });

  it("shows the archive, with when each agent was retired, when the server sent one", async () => {
    await renderClientPage(
      page,
      routes({
        [ARCHIVED_QUERY]: [
          agent({
            id: "a-old",
            name: "Old receptionist",
            status: "archived",
            archived_at: "2026-07-02T09:30:00Z",
          }),
        ],
      }),
    );

    await screen.findByText("Old receptionist");
    const archive = screen
      .getByRole("heading", { name: "Deleted (1)" })
      .closest("details") as HTMLElement;
    expect(within(archive).getByText("Old receptionist")).toBeTruthy();
    /* Read off the SECTION's own text, not by a regex over the document: "Retired " sits
       on a `<span>` inside an `<a>` that also matches it, and a bare `getByText` there
       fails on "found multiple elements" for a reason that has nothing to do with the
       claim. The date is asserted with it so this pins `archived_at` being rendered in IST
       rather than merely the word appearing. */
    expect(archive.textContent).toContain("Deleted 02 Jul");
    // And it is not in the working roster, which is the whole reason it is a second read.
    expect(within(roster()).queryByText("Old receptionist")).toBeNull();
  });

  it("renders a refusal rather than an absent section when the archive read failed", async () => {
    const { container } = await renderClientPage(
      page,
      routes({
        [ARCHIVED_QUERY]: problem(503, { title: "Service unavailable" }),
      }),
    );

    await screen.findByRole("alert");
    // The working roster still paints — one failed read must not take the screen with it.
    expect(screen.getByText("Reception")).toBeTruthy();
    expect(container.textContent).not.toContain("Deleted");
  });
});

/**
 * WHICH AGENTS ARE OFF THE ACCOUNT DEFAULT — the roster's own model question (D-454/455).
 *
 * `/c/<slug>/settings/models` tells an owner in as many words that "one agent can be put
 * on a different model from the rest", and the roster is where they would look for which.
 * It is a MONEY question, not a curiosity: a per-agent override is charged at the plan's
 * `llm_model_surcharge` for every minute that agent runs (D-455), so the busiest agent on
 * the dearest model is the combination nobody sets on purpose and nobody could find.
 *
 * The badge is read off `llm_tier_source`, never off `llm_tier !== null`. The two agree
 * today; the day the server adds a fourth level the derived version starts badging agents
 * as having their OWN model when they do not, on the one screen an owner scans for exactly
 * that — and it would be silent about it.
 */
describe("the roster says which agents carry their own AI model", () => {
  it("names the tier on an agent that overrides, and on no other row", async () => {
    await renderClientPage(
      page,
      routes({
        "/v1/agents": [
          agent({
            id: "a-own",
            name: "Front desk",
            llm_tier: "plus",
            llm_tier_effective: "plus",
            llm_tier_label: "Plus",
            llm_tier_source: "agent",
            llm_surcharged: true,
          }),
          agent({ id: "a-inherits", name: "Weekend line" }),
        ],
      }),
    );

    await screen.findByText("Front desk");
    const live = roster();
    const own = within(live)
      .getByText("Front desk")
      .closest("li") as HTMLElement;
    const inherits = within(live)
      .getByText("Weekend line")
      .closest("li") as HTMLElement;

    expect(own.textContent).toContain("AI model: Plus");
    // The default is NOT printed on every row: a column of identical identifiers hides the
    // one row that differs, which is the opposite of what a roster scan is for.
    expect(inherits.textContent).not.toContain("Standard");
    expect(inherits.textContent).not.toContain("AI model");
  });

  it("says nothing about an agent following its organisation's choice", async () => {
    // `organization` is the client having chosen — for ALL their agents. It is the
    // settings screen's fact, not this row's: badging it here would mark every agent on
    // the account and say nothing about any of them.
    await renderClientPage(
      page,
      routes({
        "/v1/agents": [
          agent({
            id: "a-org",
            name: "Front desk",
            llm_tier: null,
            llm_tier_effective: "plus",
            llm_tier_label: "Plus",
            llm_tier_source: "organization",
            llm_surcharged: true,
          }),
        ],
      }),
    );

    await screen.findByText("Front desk");
    const row = within(roster())
      .getByText("Front desk")
      .closest("li");
    expect(row!.textContent).not.toContain("AI model");
  });
});

describe("the activity figures come from the server or are absent", () => {
  it("prints the call count and when the agent was last used", async () => {
    await renderClientPage(
      page,
      routes({
        "/v1/agents/stats": [
          stats({ calls_total: 4102, last_call_at: "2026-08-20T11:05:00Z" }),
        ],
        // The lifetime line is what a row shows when today's figures cannot be read.
        "/v1/analytics/agents-today": problem(500, { title: "Server error" }),
      }),
    );

    await screen.findByText("Reception");
    const working = roster();
    expect(await within(working).findByText(/4,102 calls/)).toBeTruthy();
    expect(within(working).getByText(/ · last /)).toBeTruthy();
  });

  it("says nothing at all rather than '0 calls' while the figures have not arrived", async () => {
    // The stats route answers for a DIFFERENT agent, so this agent has no row — the same
    // shape as a request still in flight. "This agent has taken 0 calls" is a claim about
    // a client's business, and a missing answer is not evidence for it. Today's read is
    // held in flight too: once it answers, "Today: 0 calls" is the server's own word.
    const { container } = await renderClientPage(
      page,
      routes({
        "/v1/agents/stats": [stats({ agent_id: "someone-else" })],
        "/v1/analytics/agents-today": stillLoading(),
      }),
    );

    await screen.findByText("Reception");
    expect(container.textContent).not.toMatch(/\d calls?\b/);
  });
});

describe("how changes take effect", () => {
  it("reads the call-cap bounds off the API instead of hardcoding ten minutes", async () => {
    const { container } = await renderClientPage(
      page,
      routes({
        "/v1/agents/lanes": {
          ...LANES,
          call_cap_default_s: 900,
          call_cap_min_s: 120,
          call_cap_max_s: 1800,
        },
      }),
    );

    // WAIT FOR THE BODY, NOT THE SUMMARY. "When changes reach callers" is now the title of a
    // `<Disclosure>` (UX-DOCTRINE §3 — platform reference material, read once), and a
    // disclosure's summary paints immediately while `GET /v1/agents/lanes` is still in
    // flight. Awaiting the summary would let every assertion below run against an empty
    // body and pass vacuously, which is worse than failing.
    await screen.findByText(/Call limit: 15 minutes by default/);
    expect(container.textContent).toContain(
      "Call limit: 15 minutes by default",
    );
    expect(container.textContent).toContain("Set 2 minutes to 30 minutes");
    expect(container.textContent).not.toContain("10 minutes");
  });

  it("puts an unrecognised lane where it claims nothing, not under 'applies straight away'", async () => {
    // `lane` is a bare `string` on `LaneOut`. A split of staged-versus-everything would
    // announce a lane this build has never seen as immediate — a promise about a live
    // phone line, made from a value we do not understand.
    const { container } = await renderClientPage(
      page,
      routes({
        "/v1/agents/lanes": {
          ...LANES,
          lanes: [
            ...LANES.lanes,
            {
              field: "webhook",
              lane: "scheduled",
              precedence: 2,
              why: "Applied at the next maintenance window.",
            },
          ],
        },
      }),
    );

    // The disclosure's BODY, for the reason given on the test above.
    const immediate = (await screen.findByText("Applies straight away"))
      .parentElement;
    expect(immediate?.textContent).toContain("Its voice");
    expect(immediate?.textContent).not.toContain("Webhook");
    expect(container.textContent).toContain("Ask us");
    // The unnamed field still appears — a lane the client cannot see is worse than an ugly
    // label (FIELD_LABELS falls through to the field's name as words).
    expect(container.textContent).toContain("Webhook");
  });
});

describe("an agent has no script of its own (D-997)", () => {
  it("lists no script lane, and says scripts are on lines and campaigns", async () => {
    const { container } = await renderClientPage(page, routes());

    const immediate = (await screen.findByText("Applies straight away")).parentElement;
    expect(immediate?.textContent).toContain("Its voice");
    expect(container.textContent).not.toContain("What the agent says");
    expect(container.textContent).not.toContain("It waits for Apply");
    expect(container.textContent).not.toContain("Waits to be applied");
    expect(container.textContent).not.toContain("Script changes: only once you put them live");
    expect(container.textContent).toContain("Scripts: on each Inbound line and campaign.");
  });

  it("does not say switching on needs a script", async () => {
    const { MOVE_COPY } = await import("@/app/c/[slug]/agents/AgentLifecycle");
    expect(MOVE_COPY.activate.hint).not.toMatch(/script/i);
  });
});

describe("the page's own chrome", () => {
  it("renders no heading of its own, because the shell already prints one", async () => {
    // The shell prints "Agents" from the nav list (layout.tsx). A second heading here is a
    // visible duplicate, and the copy that drifts when the nav is renamed.
    const { container } = await renderClientPage(page, routes());

    await screen.findByText("Reception");
    expect(container.querySelectorAll("h1")).toHaveLength(0);
  });

  it("offers the way to build an agent from the roster itself", async () => {
    await renderClientPage(page, routes());

    await screen.findByText("Reception");
    const build = screen.getByRole("link", { name: /New agent/ });
    expect(build.getAttribute("href")).toBe("/c/acme/agents/new");
  });

  it("makes each row a link to that agent", async () => {
    await renderClientPage(page, routes());

    const row = await screen.findByRole("link", { name: /Reception/ });
    expect(row.getAttribute("href")).toBe("/c/acme/agents/agent-1");
  });
});

describe("a ready agent on a free trial", () => {
  it("reads as on for test calls, not as waiting", async () => {
    await renderClientPage(
      page,
      routes({
        "/v1/agents": [agent({ id: "a-ready", name: "Sravani", status: "paused", published: true })],
        "/v1/agents/stats": [],
        "/v1/trial": { on_trial: true },
      }),
    );
    expect(await screen.findByText("On for test calls")).toBeTruthy();
    expect(screen.queryByText("Ready, not taking calls")).toBeNull();
  });
});

describe("is it working today? (W8.3)", () => {
  const TODAY_PATH = "/v1/analytics/agents-today";

  it("sorts agents into Working, Off and Not live yet", () => {
    expect(rosterState(agent())).toBe("working");
    expect(rosterState(agent({ status: "paused" }))).toBe("off");
    expect(rosterState(agent({ published: false, status: "draft" }))).toBe("not_live");
  });

  it("says today's calls and interested people on the row, and offers Try it", async () => {
    await renderClientPage(
      page,
      routes({
        [TODAY_PATH]: {
          ist_date: "2026-11-28",
          timezone: "Asia/Kolkata",
          agents: [{ agent_id: "agent-1", calls: 12, answered: 9, interested: 3 }],
        },
      }),
    );
    expect(await screen.findByText(/Today: 12 calls · 3 interested/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Try it" }).getAttribute("href")).toContain(
      "/agents/agent-1?section=training",
    );
  });

  it("shows no Today line when the read fails, never a zero it does not know", async () => {
    await renderClientPage(page, routes({ [TODAY_PATH]: problem(503, { title: "Unavailable" }) }));
    await screen.findAllByText("Reception");
    await waitFor(() => expect(screen.queryByText(/Today:/)).toBeNull());
  });

  it("finds an agent by name and by state once there are more than five", async () => {
    const many = Array.from({ length: 6 }, (_, i) =>
      agent({
        id: `agent-${i}`,
        name: i === 0 ? "Night desk" : `Desk ${i}`,
        published: i !== 5,
        status: i === 5 ? "draft" : "live",
      }),
    );
    await renderClientPage(page, routes({ "/v1/agents": many, "/v1/agents/stats": [] }));
    const search = await screen.findByRole("searchbox", { name: "Find an agent" });
    fireEvent.change(search, { target: { value: "night" } });
    const list = screen.getByRole("list", { name: "Your agents" });
    await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(1));
    fireEvent.change(search, { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: /Not live yet 1/ }));
    await waitFor(() =>
      expect(within(screen.getByRole("list", { name: "Your agents" })).getAllByRole("listitem")).toHaveLength(1),
    );
  });
});
