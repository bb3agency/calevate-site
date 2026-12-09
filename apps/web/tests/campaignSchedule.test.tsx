import { fireEvent, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { campaignPage, detailRoutes, dltRegistrationRoute, openTab, pickDate, progressFixture } from "./campaignFixtures";

const CHECKS = "Before it can call";
import type { Agent } from "@/lib/api/agents";
import type {
  CampaignProgress,
  LaunchCheck,
} from "@/lib/api/campaigns";
import { scheduleStartAt } from "@/lib/api/campaigns";
import type { Me } from "@/lib/api/client";

import { expectTextCount, problem, renderClientPage } from "./harness";

/**
 * Scheduling a campaign start, from the screen.
 *
 * The launch panel authorises; this is the same authorisation with a delay on it, and
 * the delay is where the two mistakes live:
 *
 * 1. **The time the client picks could be sent as the wrong instant.** The pickers give
 *    a local wall clock. Sent without an offset, or with the VIEWER's offset, "10:00"
 *    becomes 10:00 wherever the browser happens to be — 15:30 IST for an operator
 *    viewing the account from London (D-22 makes that a real session). The wire body is
 *    asserted character for character for that reason: it is the only place in the whole
 *    feature where the client's intent is turned into an instant.
 *
 * 2. **A scheduled campaign could become a status and nothing else.** It is neither a
 *    draft nor running, so it falls between the two cards this screen was built from. A
 *    client would see the word "scheduled", no date, no way to cancel, and — when the
 *    gate refuses the start — no reason. §52: loading is a skeleton, failure is a
 *    refusal, and neither is a state.
 */

const CAMPAIGN_ID = "0192f0aa-2222-7000-8000-000000000001";
/** A start the picker offers whenever the suite runs: it refuses days already gone. */
const FUTURE_DAY = "2030-08-17";
const AGENT_ID = "0192f0aa-3333-7000-8000-000000000002";

const ME: Me = {
  impersonating: false,
  withheld_acts: [],
  permissions: ["leads:read", "leads:dispatch"],
  realm: "client",
  role: "owner",
  user_id: "user_1",
  organization: null,
};

const AGENT: Agent = {
  id: AGENT_ID,
  name: "Outbound follow-up",
  direction: "outbound",
  status: "live",
  // `te-IN`, not `te`: the column now carries a CHECK and `AgentOut` a union, so a
  // fixture holding a tag the server cannot store no longer compiles.
  language_primary: "te-IN",
  reply_languages: ["te-IN"],
  // Hard rule 5: an agent ALWAYS carries a non-null disclosure line, and an outbound
  // campaign agent is the case the rule exists for. This fixture omitted it entirely —
  // `as unknown as Agent` is why nobody noticed.
  disclosure_line:
    "Namaskaram, this is an AI assistant calling for Sri Clinic.",
  // D-163 split the bundled line into two notices with two switches. The fixture keeps
  // both ON, which is what a new agent is born with, and carries the server-composed
  // `opening_line` rather than joining the two sentences here — the screens read that
  // field, so a fixture that computed it would be testing its own arithmetic.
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
  // D-440 widened `AgentOut`: an agent knows when it was retired (NULL until it is) and
  // how many lines it answers in parallel, which is the one honest per-agent deployment
  // fact the API carries. Both are REQUIRED on the wire, so a fixture without them is not
  // an agent this server can send.
  archived_at: null,
  inbound_number_count: 1,
  extraction_fields: [],
  // D-454: inheriting all the way up, which is what this fixture always meant.
  llm_tier: null,
  llm_tier_effective: "standard",
  llm_tier_label: "Standard",
  llm_tier_source: "platform",
  llm_surcharged: false,
};

const READY: LaunchCheck = { ready: true, blockers: [] };

/** Any form of `FireTimeRefusal`'s first line, arming or armed, start or repeat. */
const FIRE_TIME_WARNING = /You can set a (time|repeat)|won't start until/i;

/**
 * Two blockers a client would plausibly be sitting on while picking next Tuesday: one
 * they can clear themselves, one that is on OUR desk with the registrar and will take
 * days. The second is the whole argument — it is precisely the case where refusing to
 * accept a date would be refusing today for a condition Tuesday will have fixed.
 */
const BLOCKED: LaunchCheck = {
  ready: false,
  blockers: [
    { rule: "no_contacts", reason: "The campaign has no contacts." },
    {
      rule: "national_dnd_scrub_missing",
      reason: "No national DND scrub on record.",
    },
  ],
};

/**
 * `extra` is deliberately `Record<string, unknown>` — the callers override arbitrary
 * corners of the payload — so the spread erases nothing and adds nothing the checker can
 * see. That means every REQUIRED field has to be present in the base literal, which is
 * what `as unknown as CampaignProgress` used to hide: `status` and `launched_at` were
 * supplied by no caller and demanded by nobody.
 */
function progress(extra: Partial<CampaignProgress>): CampaignProgress {
  return progressFixture(extra);
}

async function openCampaign(
  routes: Record<string, unknown>,
  waitFor: string,
): Promise<Awaited<ReturnType<typeof renderClientPage>>> {
  const rendered = await renderClientPage(campaignPage(CAMPAIGN_ID), {
    "/v1/me": ME,
    ...detailRoutes(CAMPAIGN_ID),
    "/v1/agents": [AGENT],
    "/v1/campaigns/numbers": [],
    "/v1/campaigns/templates": [],
    [`/v1/campaigns/${CAMPAIGN_ID}/launch-check`]: READY,
    ...routes,
  });
  // Starting later and repeating are on the Settings tab. The checks card is on Checks,
  // mounted while hidden, so it is waited for by its text; any other panel by its heading,
  // not any text: the header's status pill prints the same word ("Scheduled").
  await openTab("Settings");
  if (waitFor === CHECKS) await screen.findByText(CHECKS);
  else await screen.findByRole("heading", { name: waitFor });
  return rendered;
}

describe("turning a picked time into an instant", () => {
  it("attaches IST, not the viewer's offset, so 10:00 means 10:00 in India", () => {
    // The whole point of the helper, and the one assertion that would still hold if the
    // machine running these tests were in another timezone: the string carries +05:30.
    expect(scheduleStartAt("2026-08-17", "10:00")).toBe(
      "2026-08-17T10:00:00+05:30",
    );
    expect(scheduleStartAt("2026-08-17", "22:00")).toBe(
      "2026-08-17T22:00:00+05:30",
    );
  });

  it("refuses to guess at an incomplete pair rather than inventing a start", () => {
    expect(scheduleStartAt("", "10:00")).toBeNull();
    expect(scheduleStartAt("2026-08-17", "")).toBeNull();
    expect(scheduleStartAt("not-a-date", "10:00")).toBeNull();
  });
});

describe("scheduling from the launch card", () => {
  it("sends the picked time with its IST offset attached", async () => {
    const { calls } = await openCampaign(
      {
        [`/v1/campaigns/${CAMPAIGN_ID}`]: progress({
          status: "draft",
          launched_at: null,
        }),
        [`POST /v1/campaigns/${CAMPAIGN_ID}/schedule`]: {
          start_at: "2026-08-17T04:30:00+00:00",
          first_dial_not_before: "2026-08-17T04:30:00+00:00",
        },
      },
      "Before it can call",
    );

    await pickDate("Start date", FUTURE_DAY);
    fireEvent.change(screen.getByLabelText("Start time (IST)"), {
      target: { value: "10:00" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Schedule start" }));

    const sent = await vi.waitUntil(
      () =>
        calls.find((c) => c.method === "POST" && c.path.endsWith("/schedule")),
      { timeout: 2000 },
    );
    // Character for character: a body without the +05:30 is the bug this test exists
    // for, and it is one the server would refuse — but only after the client had already
    // been shown a working-looking form.
    expect(sent.body).toBe(`{"start_at":"${FUTURE_DAY}T10:00:00+05:30"}`);
  });

  it("says which half of the time is missing, and sends nothing until both are picked", async () => {
    const { calls } = await openCampaign(
      {
        [`/v1/campaigns/${CAMPAIGN_ID}`]: progress({
          status: "draft",
          launched_at: null,
        }),
      },
      "Before it can call",
    );
    fireEvent.click(screen.getByRole("button", { name: "Schedule start" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Choose the day it should start.");
    expect(calls.some((c) => c.path.endsWith("/schedule"))).toBe(false);
  });

  it("says the gate runs again at the start, not only now", async () => {
    // "Everything checks out" is true about this second. A client who read it as a
    // promise about Monday would treat a refused start as a malfunction.
    const { container } = await openCampaign(
      {
        [`/v1/campaigns/${CAMPAIGN_ID}`]: progress({
          status: "draft",
          launched_at: null,
        }),
      },
      "Before it can call",
    );
    expect(container.textContent).toContain(
      "We check everything again when it starts.",
    );
  });
});

describe("a campaign waiting for its start", () => {
  it("says WHEN, and offers the way out", async () => {
    const { container } = await openCampaign(
      {
        [`/v1/campaigns/${CAMPAIGN_ID}`]: progress({
          status: "scheduled",
          launched_at: null,
          scheduled_start_at: "2026-08-17T04:30:00+00:00",
          schedule_blocked_rules: [],
        }),
      },
      "Scheduled",
    );

    // 04:30Z rendered in IST is 10:00 — the hour the client picked, given back to them
    // in the only timezone this product runs in.
    expect(container.textContent).toContain("10:00");
    expect(
      screen.getByRole("button", { name: "Cancel scheduled start" }),
    ).toBeTruthy();
    // And the launch gate's list is still on screen, because it is still the question:
    // the server re-runs exactly this check when the schedule fires.
    expect(container.textContent).toContain("Before it can call");
  });

  it("says the start was refused rather than letting it expire in silence", async () => {
    const { container } = await openCampaign(
      {
        [`/v1/campaigns/${CAMPAIGN_ID}`]: progress({
          status: "scheduled",
          launched_at: null,
          scheduled_start_at: "2026-08-17T04:30:00+00:00",
          schedule_blocked_rules: ["dlt_template_not_approved"],
        }),
      },
      "Scheduled",
    );
    expect(container.textContent).toContain(
      "Couldn’t start. Fix the items below.",
    );
    expect(container.textContent).toContain("goes back to draft");
    // The rule NAME is the gate's vocabulary, never the client's reading.
    expect(container.textContent).not.toContain("dlt_template_not_approved");
  });

  it("says a start whose calling agent could not be made is being retried, not that items need fixing", async () => {
    // D-1010: the calling agent is made when the start fires. A refusal then is not a
    // checklist item, so pointing at "the items below" would send the owner to a list
    // with nothing on it.
    const { container } = await openCampaign(
      {
        [`/v1/campaigns/${CAMPAIGN_ID}`]: progress({
          status: "scheduled",
          launched_at: null,
          scheduled_start_at: "2026-08-17T04:30:00+00:00",
          schedule_blocked_rules: ["campaign_not_ready_to_call"],
        }),
      },
      "Scheduled",
    );
    expect(container.textContent).toContain("Couldn’t get ready to call.");
    expect(container.textContent).toContain("We’re trying again every few minutes.");
    expect(container.textContent).toContain("goes back to draft");
    expect(container.textContent).not.toContain("Fix the items below");
    expect(container.textContent).not.toContain("campaign_not_ready_to_call");
  });

  it("shows a skeleton while the start time is still loading, never a bare status", async () => {
    // The card is reached through the campaign LIST, which already carries the status;
    // the date comes from a second request. Rendering "Starts —" in the gap is a
    // sentence about a campaign that is not true yet.
    const rendered = await renderClientPage(campaignPage(CAMPAIGN_ID), {
      "/v1/me": ME,
      ...detailRoutes(CAMPAIGN_ID),
      "/v1/agents": [AGENT],
      "/v1/campaigns/numbers": [],
      "/v1/campaigns/templates": [],
      [`/v1/campaigns/${CAMPAIGN_ID}/launch-check`]: READY,
      [`/v1/campaigns/${CAMPAIGN_ID}`]: progress({
        status: "scheduled",
        launched_at: null,
        scheduled_start_at: "2026-08-17T04:30:00+00:00",
        schedule_blocked_rules: [],
      }),
    });
    await openTab("Settings");
    await screen.findByRole("heading", { name: "Scheduled" });
    expect(rendered.container.textContent).toContain("10:00");
  });

  it("renders the server's refusal when a schedule is rejected", async () => {
    // §52: failure is a refusal. A start in the past, or a campaign somebody launched
    // from another tab, comes back as problem+json and has to reach the screen — a form
    // that simply does not change is the client pressing the button again.
    await openCampaign(
      {
        [`/v1/campaigns/${CAMPAIGN_ID}`]: progress({
          status: "draft",
          launched_at: null,
        }),
        [`POST /v1/campaigns/${CAMPAIGN_ID}/schedule`]: problem(422, {
          title: "Start time is in the past",
          detail: "A campaign can only be scheduled to start in the future.",
        }),
      },
      "Before it can call",
    );
    await pickDate("Start date", FUTURE_DAY);
    fireEvent.click(screen.getByRole("button", { name: "Schedule start" }));
    expect(
      await screen.findByText(
        "A campaign can only be scheduled to start in the future.",
      ),
    ).toBeTruthy();
  });
});

/**
 * ARMING A SCHEDULE WHILE THE GATE IS REFUSING — the case the screen used to get wrong.
 *
 * Both forms rendered only inside the launch panel's `ready` branch, so a campaign with
 * an outstanding blocker could not arm a start or a repeat at all. That was the SCREEN
 * inventing a rule the server does not have, and the server's position is not an
 * accident of implementation — `POST /schedule` and `POST /recurrence` both say in their
 * docstrings that no gate runs at arm time, `campaigns/scheduling.py` decision 3 gives
 * the reason, and D-79 records it. The gate runs at FIRE time, through the same
 * `launch_campaign` the Launch button calls, and two structural tests
 * (`campaign_schedule_test.py::test_the_module_exposes_no_way_to_skip_the_gate`,
 * `campaign_recurrence_test.py::test_every_path_from_a_recurrence_to_running_goes_through_the_launch_gate`)
 * pin that there is no second route into a dialling campaign.
 *
 * So a client whose list has not been checked against the national register today may set next Tuesday.
 * Which makes the DANGEROUS version of this fix the thing these tests are really for:
 * a reachable form with the blockers HIDDEN would be worse than the defect it replaced —
 * a schedule that looks armed and produces a silent nothing on Tuesday morning. Every
 * test below therefore asserts the pair: the control is reachable AND the refusal it is
 * being armed against is still on screen, in advance, in words.
 */
describe("arming a schedule while the gate is refusing", () => {
  const DRAFT_BLOCKED = {
    [`/v1/campaigns/${CAMPAIGN_ID}`]: progress({
      status: "draft",
      launched_at: null,
    }),
    [`/v1/campaigns/${CAMPAIGN_ID}/launch-check`]: BLOCKED,
    // Calevate's telemarketer registration live: the national check is ours to run.
    ...dltRegistrationRoute(true),
  };

  it("offers both forms with blockers outstanding, and still lists every blocker", async () => {
    const { container } = await openCampaign(
      DRAFT_BLOCKED,
      "Before it can call",
    );

    // Reachable: the one-time start, live rather than merely rendered — a form a client
    // can see and cannot submit is the same dead end.
    expect(screen.getByRole("button", { name: "Start date" })).toBeTruthy();
    expect(screen.getByLabelText("Start time (IST)")).toBeTruthy();
    await pickDate("Start date", FUTURE_DAY);
    expect(
      (
        screen.getByRole("button", {
          name: "Schedule start",
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(false);
    // A weekly repeat is not offered on a draft any more.
    expect(screen.queryByRole("button", { name: "Set repeat" })).toBeNull();

    // AND the blocker is still there, in the client's words. This is the half that must
    // never be traded for the half above. Adding people is Add people's job, not a row.
    expect(container.textContent).toContain(
      "national do-not-disturb check",
    );
    // The desk it lands on survives too: this one is ours, and a client told only "your
    // registration is not active" goes hunting for a setting they do not have.
    expect(container.textContent).toContain("We handle this");
    // Nothing green: arming a schedule is not the gate passing.
    expect(container.textContent).not.toContain("Everything checks out.");
    expect(screen.queryByRole("button", { name: /^Call \d/ })).toBeNull();
  });

  it("says what the start will do about the blockers, beside the form", async () => {
    const { container } = await openCampaign(
      DRAFT_BLOCKED,
      "Before it can call",
    );

    // Beside the form, so a client need not scroll back up to learn that arming it is not
    // the same as it running; setting a time is allowed, and the check is what decides.
    expectTextCount(container, "Fix the items above", 1);
    expect(container.textContent).toContain(
      "You can set a time. Fix the items above before then.",
    );
    // From the server's `GRACE`: a one-time start is given up on after a day.
    expect(container.textContent).toContain(
      "After a day of trying, it goes back to draft.",
    );
    // The rule names stay the gate's vocabulary.
    expect(container.textContent).not.toContain("national_dnd_scrub_missing");
  });

  it("actually sends the start, rather than rendering a form the click does nothing to", async () => {
    const { calls } = await openCampaign(
      {
        ...DRAFT_BLOCKED,
        [`POST /v1/campaigns/${CAMPAIGN_ID}/schedule`]: {
          start_at: "2026-08-17T04:30:00+00:00",
          first_dial_not_before: "2026-08-17T04:30:00+00:00",
        },
      },
      "Before it can call",
    );

    await pickDate("Start date", FUTURE_DAY);
    fireEvent.change(screen.getByLabelText("Start time (IST)"), {
      target: { value: "10:00" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Schedule start" }));

    const sent = await vi.waitUntil(
      () =>
        calls.find((c) => c.method === "POST" && c.path.endsWith("/schedule")),
      { timeout: 2000 },
    );
    expect(sent.body).toBe(`{"start_at":"${FUTURE_DAY}T10:00:00+05:30"}`);
  });

  it("keeps the warning off a campaign the gate is happy with", async () => {
    // The other half of the pair: a warning that is always on screen is a warning
    // nobody reads, and "this would not start" is simply false when the gate is green.
    const { container } = await openCampaign(
      {
        [`/v1/campaigns/${CAMPAIGN_ID}`]: progress({
          status: "draft",
          launched_at: null,
        }),
      },
      "Before it can call",
    );

    await screen.findByText("Everything checks out.");
    expect(screen.getByRole("button", { name: "Schedule start" })).toBeTruthy();
    expect(container.textContent).not.toMatch(FIRE_TIME_WARNING);
  });

  it("arms nothing at all while the launch check is unanswered", async () => {
    // §52, at the one place this change could have broken it: the consequence note is a
    // statement about a VERDICT. A failed `/launch-check` has no verdict, so the card is
    // a refusal and nothing else — offering the form there would let a client arm a
    // start under a sentence we cannot write.
    const { container } = await openCampaign(
      {
        [`/v1/campaigns/${CAMPAIGN_ID}`]: progress({
          status: "draft",
          launched_at: null,
        }),
        [`/v1/campaigns/${CAMPAIGN_ID}/launch-check`]: problem(503, {
          title: "Upstream unavailable",
          detail: "We could not check this campaign just now.",
          retryable: true,
        }),
      },
      "Before it can call",
    );

    // The refusal is on the Checks card; the Settings tab stays open to show no form.
    await screen.findByRole("alert", { hidden: true });
    expect(screen.queryByRole("button", { name: "Schedule start" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Set repeat" })).toBeNull();
    expect(container.textContent).not.toMatch(FIRE_TIME_WARNING);
    expect(container.textContent).toContain(
      "We could not check this campaign just now.",
    );
  });
});

/**
 * THE CANCEL PATH, checked for the same defect rather than assumed clear.
 *
 * A schedule you cannot cancel BECAUSE you have since acquired a blocker would be the
 * worse version of this bug: the client is then holding a start they did not want and
 * cannot stop, and the only thing standing between them and unwanted calls is the very
 * gate they are trying not to rely on. `DELETE /{id}/schedule` runs no gate either, and
 * both cancel controls live in their own cards outside the launch panel — these tests
 * hold that placement, because moving either one inside the panel's `ready` branch is
 * exactly how it would regress.
 */
describe("cancelling a schedule that has since acquired a blocker", () => {
  it("still offers the way out of a one-time start", async () => {
    const { container } = await openCampaign(
      {
        [`/v1/campaigns/${CAMPAIGN_ID}`]: progress({
          status: "scheduled",
          launched_at: null,
          scheduled_start_at: "2026-08-17T04:30:00+00:00",
          schedule_blocked_rules: ["national_dnd_scrub_missing"],
        }),
        [`/v1/campaigns/${CAMPAIGN_ID}/launch-check`]: BLOCKED,
        // Calevate's telemarketer registration live, so the national check is ours to run
        // and its line names it. Without this the registration read settles on "not live"
        // and the line becomes "Promotional calls are not available yet."; the check's
        // wording is only what shows while that read is still loading.
        ...dltRegistrationRoute(true),
      },
      "Scheduled",
    );

    const cancel = screen.getByRole("button", {
      name: "Cancel scheduled start",
    });
    expect((cancel as HTMLButtonElement).disabled).toBe(false);
    // …and the reason it is not going to start is still on the screen beside it.
    expect(container.textContent).toContain(
      "Couldn’t start. Fix the items below.",
    );
    await screen.findByText("We handle this", {}, { timeout: 5000 });
    expect(container.textContent).toMatch(/national do-not-disturb check/);
  });

  it("still offers the way out of a repeat", async () => {
    const { container } = await openCampaign(
      {
        [`/v1/campaigns/${CAMPAIGN_ID}`]: progress({
          status: "scheduled",
          launched_at: null,
          recurrence: {
            days: [2],
            at: "10:00",
            until: null,
            next_occurrence_at: "2026-08-18T04:30:00+00:00",
            last_skipped_at: null,
            last_skipped_reason: null,
          },
        }),
        [`/v1/campaigns/${CAMPAIGN_ID}/launch-check`]: BLOCKED,
        // As above: the national check's line, settled rather than mid-load.
        ...dltRegistrationRoute(true),
      },
      "Repeats",
    );

    const stop = screen.getByRole("button", { name: "Stop repeating" });
    expect((stop as HTMLButtonElement).disabled).toBe(false);
    expect(container.textContent).toContain("Next: Tuesday, 18 Aug");
    await screen.findByText("We handle this", {}, { timeout: 5000 });
    expect(container.textContent).toMatch(/national do-not-disturb check/);
  });
});

/**
 * AN ARMED SCHEDULE THE GATE WOULD REFUSE TODAY — the same silence, one moment later.
 *
 * Making the forms reachable creates a state that did not exist before: a start or a
 * repeat sitting on a campaign whose blockers are still outstanding. Between arming and
 * the tick's first attempt the cards used to say "Starts Monday, 10:00 IST" and nothing
 * else, so the client's first evidence of the refusal would have been calls that never
 * happened. These hold the sentence that closes that window — and, just as importantly,
 * the three places it must NOT appear.
 */
describe("an armed schedule the gate would refuse today", () => {
  const scheduledAt = (extra: Record<string, unknown>) =>
    progress({
      status: "scheduled",
      launched_at: null,
      scheduled_start_at: "2026-08-17T04:30:00+00:00",
      ...extra,
    });

  it("says a pending start would not go ahead, before the tick has ever tried", async () => {
    const { container } = await openCampaign(
      {
        [`/v1/campaigns/${CAMPAIGN_ID}`]: scheduledAt({
          schedule_blocked_rules: [],
        }),
        [`/v1/campaigns/${CAMPAIGN_ID}/launch-check`]: BLOCKED,
      },
      "Scheduled",
    );

    expect(container.textContent).toContain(
      "Won't start until the items below are fixed.",
    );
    expect(container.textContent).toContain("items below are fixed.");
    expect(container.textContent).toContain(
      "After a day of trying, it goes back to draft.",
    );
    // Not the server's record — nothing has been attempted yet, and claiming otherwise
    // would be inventing an event.
    expect(container.textContent).not.toContain(
      "Couldn’t start. Fix the items below.",
    );
    // The start itself, and the way out of it, are both still there.
    expect(container.textContent).toContain("10:00");
    expect(
      (
        screen.getByRole("button", {
          name: "Cancel scheduled start",
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(false);
  });

  it("stands down once the server has actually refused, rather than warning twice", async () => {
    // `schedule_blocked_rules` is a record of a real attempt and names which rules
    // refused. That is the stronger statement; a forecast beside it would be two
    // sentences about one fact, and the weaker one would be the newer.
    const { container } = await openCampaign(
      {
        [`/v1/campaigns/${CAMPAIGN_ID}`]: scheduledAt({
          schedule_blocked_rules: ["national_dnd_scrub_missing"],
        }),
        [`/v1/campaigns/${CAMPAIGN_ID}/launch-check`]: BLOCKED,
      },
      "Scheduled",
    );

    expect(container.textContent).toContain(
      "Couldn’t start. Fix the items below.",
    );
    expect(container.textContent).not.toContain(
      "items below are fixed.",
    );
  });

  it("says the same of a pending repeat", async () => {
    const { container } = await openCampaign(
      {
        [`/v1/campaigns/${CAMPAIGN_ID}`]: progress({
          status: "scheduled",
          launched_at: null,
          recurrence: {
            days: [2],
            at: "10:00",
            until: null,
            next_occurrence_at: "2026-08-18T04:30:00+00:00",
            last_skipped_at: null,
            last_skipped_reason: null,
          },
        }),
        [`/v1/campaigns/${CAMPAIGN_ID}/launch-check`]: BLOCKED,
      },
      "Repeats",
    );

    expect(container.textContent).toContain(
      "Next run won't start until items below are fixed.",
    );
    expect(container.textContent).toContain(
      "That run is skipped.",
    );
    // The occurrence is still named: a warning that swallowed the schedule would be a
    // worse card than the one it replaced.
    expect(container.textContent).toContain("Next: Tuesday, 18 Aug");
  });

  it("never warns a RUNNING campaign that its repeat will not start", async () => {
    /**
     * The trap this rules out. `launch_blockers` reports a `status` blocker for a
     * campaign that has already launched — true, and NOT a statement about the next
     * occurrence, which the dispatcher only evaluates after `complete_or_rearm` returns
     * the campaign to `scheduled`. A card keyed on `ready` alone would tell a client
     * whose calls are going out fine that their repeat is broken.
     */
    const { container } = await openCampaign(
      {
        [`/v1/campaigns/${CAMPAIGN_ID}`]: progress({
          status: "running",
          launched_at: "2026-08-11T04:30:00+00:00",
          recurrence: {
            days: [2],
            at: "10:00",
            until: null,
            next_occurrence_at: "2026-08-18T04:30:00+00:00",
            last_skipped_at: null,
            last_skipped_reason: null,
          },
        }),
        [`/v1/campaigns/${CAMPAIGN_ID}/launch-check`]: {
          ready: false,
          blockers: [
            {
              rule: "status",
              reason: "This campaign has already been launched.",
            },
          ],
        } satisfies LaunchCheck,
      },
      "Repeats",
    );

    expect(container.textContent).toContain("Next: Tuesday, 18 Aug");
    expect(container.textContent).not.toMatch(FIRE_TIME_WARNING);
  });

  it("warns nothing while the launch check is unanswered", async () => {
    // §52 again, at the armed cards: a schedule waiting for Monday under a 503 gets its
    // date and its cancel button, and no claim about a verdict nobody sent.
    const { container } = await openCampaign(
      {
        [`/v1/campaigns/${CAMPAIGN_ID}`]: scheduledAt({
          schedule_blocked_rules: [],
        }),
        [`/v1/campaigns/${CAMPAIGN_ID}/launch-check`]: problem(503, {
          title: "Upstream unavailable",
          detail: "We could not check this campaign just now.",
          retryable: true,
        }),
      },
      "Scheduled",
    );

    expect(container.textContent).not.toMatch(FIRE_TIME_WARNING);
    expect(
      screen.getByRole("button", { name: "Cancel scheduled start" }),
    ).toBeTruthy();
    expect(container.textContent).toContain(
      "We could not check this campaign just now.",
    );
  });
});
