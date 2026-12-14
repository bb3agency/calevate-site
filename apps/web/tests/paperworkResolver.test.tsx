import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { TryIt } from "@/app/c/[slug]/agents/[agentId]/sections/tryIt";
import { TestCallForm } from "@/app/c/[slug]/campaigns/CampaignBoosters";
import MakeCallPage from "@/app/c/[slug]/make-a-call/page";
import { TrialCallCard } from "@/app/c/[slug]/TrialCallPanel";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { paperworkKinds } from "@/components/paperwork/context";
import { numbersToConfirm, ownerNames } from "@/components/paperwork/PaperworkDialog";
import type { LegalReadiness } from "@/lib/api/agreements";
import { useAgentLifecycle } from "@/lib/api/agents";
import { ApiProblem } from "@/lib/api/client";
import { useLaunchCampaign } from "@/lib/api/campaigns";
import { useLineTestCall, useLineTestNumbers } from "@/lib/api/inboundLines";
import { useClientRealm } from "@/lib/api/session";
import type { TrialCallResult, TrialPanel } from "@/lib/api/trialCalls";

import { LEGAL_READY, OWNER_ME, agentRow } from "./fixtures/sharedReads";
import { CALLING_NUMBERS_PATH, noReply, problem, renderClientPage, type ApiCall } from "./harness";

/**
 * A REFUSAL FOR PAPERWORK IS ACCEPTED WHERE IT HAPPENS. A test call, a publish, a launch or a
 * call refused for unaccepted agreements, the no-cold-calls pledge or unconfirmed calling
 * numbers opens one dialog in place, instead of naming a screen the trial sidebar may hide;
 * accepting runs the refused action again. Only the account owner may accept, and anyone else
 * is told whom to ask, with nothing to follow.
 *
 * And "this number is my own" is required wherever a test call is placed, since the server
 * refuses a test call to any other number; a number this account already said was its own
 * starts ticked.
 */

afterEach(cleanup);

const STATEMENT = LEGAL_READY.acceptance_statement_version;

/** Two agreements outstanding. */
const AGREEMENTS_DUE = {
  ...LEGAL_READY,
  may_operate: false,
  outstanding_documents: 2,
  documents: LEGAL_READY.documents.map((doc, at) =>
    at < 2
      ? {
          ...doc,
          state: "never_accepted" as const,
          headline: "Not accepted yet",
          accepted_at: null,
          accepted_by_name: null,
          accepted_version: null,
        }
      : doc,
  ),
} satisfies LegalReadiness;

const PLEDGE_DUE = {
  accepted_at: null,
  accepted_version: null,
  is_current: false,
  pledge_text: "No cold calls.",
  text_sha256: "c".repeat(64),
  version: 2,
};
const PLEDGE_TAKEN = { ...PLEDGE_DUE, is_current: true, accepted_version: 2, accepted_at: "2026-12-01T05:00:00Z" };

function blocked(rule: string): TrialCallResult {
  return {
    status: "blocked",
    call_handle: null,
    blocked_reason: "Not yet.",
    blocked_rule: rule,
    call_id: null,
    caller_number: null,
  };
}

function queued(callId: string): TrialCallResult {
  return { ...blocked(""), status: "queued", blocked_reason: null, blocked_rule: null, call_id: callId };
}

/** Answers in turn, then repeats the last. */
function inTurn(...answers: unknown[]) {
  let at = 0;
  return () => answers[Math.min(at++, answers.length - 1)];
}

function trialPanel(over: Partial<TrialPanel> = {}): TrialPanel {
  return {
    on_trial: true,
    paid_test_calls: false,
    status: "active",
    ends_at: "2026-12-20T17:28:00Z",
    days_remaining: 3,
    free_minutes: 30,
    minutes_used: 4,
    minutes_left: 26,
    calls_today: 2,
    daily_cap: 10,
    max_call_seconds: 180,
    pledge_accepted: true,
    shared_line: false,
    needs_number: false,
    can_call: true,
    blocked_reason: null,
    ...over,
  };
}

const posts = (calls: ApiCall[], path: string) => calls.filter((c) => c.method === "POST" && c.path === path);

async function acceptInDialog(name: string, ticks: RegExp[]) {
  const dialog = await screen.findByRole("dialog", { name });
  for (const tick of ticks) {
    await waitFor(() => expect(within(dialog).getByRole("checkbox", { name: tick })).toBeTruthy());
    fireEvent.click(within(dialog).getByRole("checkbox", { name: tick }));
  }
  await act(async () => {
    fireEvent.click(within(dialog).getByRole("button", { name: /Accept and try again/ }));
  });
}

describe("which refusals are paperwork", () => {
  const refusal = (code: string, fields?: { field: string; rule: string; message: string }[]) =>
    new ApiProblem(422, { type: `https://calevate.tech/problems/${code}`, detail: "No.", kind: "business_rule", fields });

  it("reads the rule from a problem, a launch's list, or a refused call's answer", () => {
    expect(paperworkKinds(refusal("agreements_not_accepted"))).toEqual(["agreements"]);
    expect(paperworkKinds(refusal("a2p_number_undeclared"))).toEqual(["numbers"]);
    expect(
      paperworkKinds(
        refusal("campaign_launch_blocked", [
          { field: "a2p_declaration_missing", rule: "a2p_declaration_missing", message: "" },
          { field: "kyc_missing", rule: "kyc_missing", message: "" },
          { field: "agreements_not_accepted", rule: "agreements_not_accepted", message: "" },
          { field: "outbound_pledge_outdated", rule: "outbound_pledge_outdated", message: "" },
        ]),
      ),
    ).toEqual(["pledge", "agreements", "numbers"]);
    expect(paperworkKinds(blocked("outbound_pledge_missing"))).toEqual(["pledge"]);
    expect(paperworkKinds("agreements_not_accepted")).toEqual(["agreements"]);
  });

  it("leaves every other refusal alone, the own-number rule and a prototype key included", () => {
    expect(paperworkKinds(refusal("kyc_missing"))).toEqual([]);
    expect(paperworkKinds(blocked("a2p_test_call_own_number_only"))).toEqual([]);
    expect(paperworkKinds(blocked("constructor"))).toEqual([]);
    expect(paperworkKinds(queued("c1"))).toEqual([]);
    expect(paperworkKinds(new Error("network"))).toEqual([]);
  });

  it("names the owners to ask, and confirms the numbers already confirmed with the new ones", () => {
    expect(ownerNames([{ role: "owner", name: "Asha" }, { role: "staff", name: "Ravi" }])).toBe("Asha");
    expect(ownerNames([{ role: "owner", name: "Asha" }, { role: "owner", name: "Meena" }])).toBe("Asha or Meena");
    expect(ownerNames([{ role: "owner", name: null }])).toBeNull();
    expect(
      numbersToConfirm({
        attested: true,
        state: "notified",
        declared_clis: ["+918000000001"],
        undeclared_clis: ["+918000000002", "+918000000001"],
      } as never),
    ).toEqual(["+918000000001", "+918000000002"]);
  });
});

describe("the dashboard's trial card", () => {
  it("takes the pledge in place when a test call is refused for it, then calls again", async () => {
    const page = await renderClientPage(<TrialCallCard trial={trialPanel()} creditsHref="/c/acme/billing" agentsHref="/c/acme/agents" newAgentHref="/c/acme/agents/first" />, {
      "/v1/me": OWNER_ME,
      "/v1/agents": [agentRow({ id: "agent-out", name: "Caller", direction: "outbound" })],
      "POST /v1/trial/calls": inTurn(blocked("outbound_pledge_missing"), queued("call-1")),
      "/v1/trial/calls/call-1": { id: "call-1", agent_id: "agent-out", agent_name: "Caller", status: "queued", status_source: "call", placed_at: new Date().toISOString(), started_at: null, duration_s: null, outcome_tag: null, business_outcome_label: null, headline: null, caller_number: null },
      "/v1/legal/readiness": LEGAL_READY,
      "GET /v1/compliance/outbound-pledge": PLEDGE_DUE,
      "POST /v1/compliance/outbound-pledge": PLEDGE_TAKEN,
    });
    await screen.findByRole("option", { name: "Caller" });
    fireEvent.change(screen.getByPlaceholderText("9876543210 or +919876543210"), { target: { value: "9876543210" } });
    fireEvent.click(screen.getByRole("checkbox", { name: /This number is my own/ }));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Make a test call" }));
    });
    await acceptInDialog("Take the no-cold-calls pledge first", [/I take the no-cold-calls pledge/]);

    await waitFor(() => expect(posts(page.calls, "/v1/trial/calls")).toHaveLength(2));
    expect(JSON.parse(posts(page.calls, "/v1/compliance/outbound-pledge")[0].body ?? "{}")).toEqual({
      version: 2,
      text_sha256: "c".repeat(64),
    });
    // The pledge was taken before the call was asked again.
    const order = page.calls.filter((c) => c.method === "POST").map((c) => c.path);
    expect(order.indexOf("/v1/compliance/outbound-pledge")).toBeLessThan(order.lastIndexOf("/v1/trial/calls"));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("offers the pledge in place rather than linking to Verify your business", async () => {
    await renderClientPage(
      <TrialCallCard trial={trialPanel({ pledge_accepted: false, can_call: false })} creditsHref="/c/acme/billing" agentsHref="/c/acme/agents" newAgentHref="/c/acme/agents/first" />,
      {
        "/v1/agents": [agentRow({ direction: "outbound" })],
        "/v1/legal/readiness": LEGAL_READY,
        "GET /v1/compliance/outbound-pledge": PLEDGE_DUE,
      },
    );
    expect(screen.queryAllByRole("link").some((a) => a.getAttribute("href")?.includes("verify-business"))).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Accept promise" }));
    const dialog = await screen.findByRole("dialog", { name: "Take the no-cold-calls pledge first" });
    expect(await within(dialog).findByText("No cold calls.")).toBeTruthy();
  });
});

const AGENT = agentRow({ id: "agent-out", name: "Varsha", direction: "outbound", published: true });

function paidPanel(): TrialPanel {
  return trialPanel({ on_trial: false, paid_test_calls: true, status: null, own_number_max_call_seconds: 900, shared_line: true });
}

function renderTryIt(extra: Record<string, unknown>) {
  return renderClientPage(<TryIt agent={AGENT} slug="acme" onTrial={false} number="98765 43210" onNumber={() => {}} />, {
    "/v1/me": OWNER_ME,
    "/v1/trial": paidPanel(),
    ...extra,
  });
}

describe("an agent's Try it", () => {
  it("accepts the agreements in place when a test call is refused for them, then calls again", async () => {
    const page = await renderTryIt({
      "POST /v1/trial/calls": inTurn(blocked("agreements_not_accepted"), queued("call-2")),
      "/v1/trial/calls/call-2": { id: "call-2", agent_id: "agent-out", agent_name: "Varsha", status: "queued", status_source: "call", placed_at: new Date().toISOString(), started_at: null, duration_s: null, outcome_tag: null, business_outcome_label: null, headline: null, caller_number: null },
      "/v1/calls/call-2": noReply(),
      "/v1/legal/readiness": AGREEMENTS_DUE,
      "POST /v1/legal/acceptances": LEGAL_READY,
    });
    fireEvent.click(await screen.findByRole("checkbox", { name: /This number is my own/ }));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Ring my phone" }));
    });
    await acceptInDialog("Accept the agreements first", [/I accept the Terms of Service and the Privacy Policy/]);

    await waitFor(() => expect(posts(page.calls, "/v1/trial/calls")).toHaveLength(2));
    // Each document accepted on its own, at its version, against the statement shown.
    expect(posts(page.calls, "/v1/legal/acceptances").map((c) => JSON.parse(c.body ?? "{}"))).toEqual([
      { slug: "terms", version: "1+pre-review", statement_version: STATEMENT },
      { slug: "privacy", version: "1+pre-review", statement_version: STATEMENT },
    ]);
  }, 10_000);

  it("reads an agreement republished while the dialog is open again, and asks for the tick again", async () => {
    const republished = {
      ...AGREEMENTS_DUE,
      documents: AGREEMENTS_DUE.documents.map((doc, at) => (at < 2 ? { ...doc, version: "2" } : doc)),
    } satisfies LegalReadiness;
    const page = await renderTryIt({
      "POST /v1/trial/calls": inTurn(blocked("agreements_not_accepted"), queued("call-2")),
      "/v1/trial/calls/call-2": { id: "call-2", agent_id: "agent-out", agent_name: "Varsha", status: "queued", status_source: "call", placed_at: new Date().toISOString(), started_at: null, duration_s: null, outcome_tag: null, business_outcome_label: null, headline: null, caller_number: null },
      "/v1/calls/call-2": noReply(),
      "/v1/legal/readiness": inTurn(AGREEMENTS_DUE, republished),
      "POST /v1/legal/acceptances": inTurn(
        problem(409, {
          type: "https://calevate.tech/problems/legal_version_not_current",
          title: "We could not complete that",
          detail: "The version of this document on your screen is out of date.",
          kind: "business_rule",
        }),
        LEGAL_READY,
      ),
    });
    fireEvent.click(await screen.findByRole("checkbox", { name: /This number is my own/ }));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Ring my phone" }));
    });
    const agreements = /I accept the Terms of Service and the Privacy Policy/;
    await acceptInDialog("Accept the agreements first", [agreements]);

    const dialog = screen.getByRole("dialog", { name: "Accept the agreements first" });
    expect(await within(dialog).findByText("This has just changed")).toBeTruthy();
    await waitFor(() => expect((within(dialog).getByRole("checkbox", { name: agreements }) as HTMLInputElement).checked).toBe(false));
    expect(posts(page.calls, "/v1/trial/calls")).toHaveLength(1);

    fireEvent.click(within(dialog).getByRole("checkbox", { name: agreements }));
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: /Accept and try again/ }));
    });
    await waitFor(() => expect(posts(page.calls, "/v1/trial/calls")).toHaveLength(2));
    // The second press accepts the version now on screen.
    expect(posts(page.calls, "/v1/legal/acceptances").map((c) => JSON.parse(c.body ?? "{}").version)).toEqual([
      "1+pre-review",
      "2",
      "2",
    ]);
  }, 10_000);

  it("requires the own-number tick, saying why, before the call can be placed", async () => {
    const page = await renderTryIt({});
    const ring = await screen.findByRole("button", { name: "Ring my phone" });
    expect(ring.getAttribute("aria-disabled")).toBe("true");
    expect(screen.getByText("Tick that this number is your own.")).toBeTruthy();
    expect(screen.getByText("Test calls can only ring a phone that is yours.")).toBeTruthy();
    await act(async () => {
      fireEvent.click(ring);
    });
    expect(posts(page.calls, "/v1/trial/calls")).toHaveLength(0);
  });

  it("starts ticked for a number this account already said is its own, asked by body", async () => {
    const page = await renderTryIt({ "POST /v1/trial/own-number": { attested: true } });
    const tick = (await screen.findByRole("checkbox", { name: /This number is my own/ })) as HTMLInputElement;
    await waitFor(() => expect(tick.checked).toBe(true), { timeout: 2_000 });
    const asked = posts(page.calls, "/v1/trial/own-number");
    expect(JSON.parse(asked[0].body ?? "{}")).toEqual({ number: "98765 43210" });
    expect(asked[0].url).not.toContain("98765");
    expect(screen.getByRole("button", { name: "Ring my phone" }).getAttribute("aria-disabled")).toBeNull();
    // Unticking is the person's word and holds.
    fireEvent.click(tick);
    expect(tick.checked).toBe(false);
  });
});

function LineTestCall() {
  const { session } = useClientRealm();
  const call = useLineTestCall(session, "line-1");
  useActionFeedback(call, { errorDisplay: "inline" });
  const saved = useLineTestNumbers(session, "line-1");
  return <TestCallForm slug="acme" call={call} saved={saved} canWrite />;
}

describe("an inbound line's and a campaign's test call", () => {
  it("reads again what did not load, so Try again in the dialog does something", async () => {
    const page = await renderClientPage(<LineTestCall />, {
      "/v1/me": OWNER_ME,
      "/v1/inbound-lines/line-1/test-numbers": { numbers: [] },
      "POST /v1/inbound-lines/line-1/test-call": blocked("outbound_pledge_missing"),
      "/v1/legal/readiness": LEGAL_READY,
      "GET /v1/compliance/outbound-pledge": inTurn(
        problem(500, { title: "Down", detail: "The pledge did not load.", kind: "dependency", retryable: true }),
        PLEDGE_DUE,
      ),
    });
    fireEvent.change(await screen.findByPlaceholderText("98765 43210"), { target: { value: "9876543210" } });
    fireEvent.click(screen.getByRole("checkbox", { name: /This number is my own/ }));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Call me" }));
    });
    const dialog = await screen.findByRole("dialog", { name: "Take the no-cold-calls pledge first" });
    fireEvent.click(await within(dialog).findByRole("button", { name: "Try again" }));
    expect(await within(dialog).findByText("I take the no-cold-calls pledge")).toBeTruthy();
    expect(page.calls.filter((c) => c.method === "GET" && c.path === "/v1/compliance/outbound-pledge")).toHaveLength(2);
  });

  it("offers the way to a number when there is none to confirm yet", async () => {
    await renderClientPage(<LineTestCall />, {
      "/v1/me": OWNER_ME,
      "/v1/inbound-lines/line-1/test-numbers": { numbers: [] },
      "POST /v1/inbound-lines/line-1/test-call": blocked("a2p_declaration_missing"),
      "/v1/legal/readiness": LEGAL_READY,
    });
    fireEvent.change(await screen.findByPlaceholderText("98765 43210"), { target: { value: "9876543210" } });
    fireEvent.click(screen.getByRole("checkbox", { name: /This number is my own/ }));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Call me" }));
    });
    const dialog = await screen.findByRole("dialog", { name: "Confirm your calling numbers first" });
    expect((await within(dialog).findByRole("link", { name: "Get a number" })).getAttribute("href")).toBe(
      "/c/acme/phone-number",
    );
    expect(within(dialog).queryByRole("button", { name: /Accept|Try again/ })).toBeNull();
  });

  it("confirms the calling numbers in place when refused for them, then calls again", async () => {
    const page = await renderClientPage(<LineTestCall />, {
      "/v1/me": OWNER_ME,
      "/v1/inbound-lines/line-1/test-numbers": { numbers: [] },
      "POST /v1/inbound-lines/line-1/test-call": inTurn(blocked("a2p_declaration_missing"), { status: "queued", call_id: "c3" }),
      "/v1/legal/readiness": LEGAL_READY,
      [`GET ${CALLING_NUMBERS_PATH}`]: {
        recorded: false,
        state: null,
        notified_on: null,
        declared_clis: [],
        attested: false,
        attested_version: null,
        effective: false,
        rented_numbers: ["+918012345678"],
        undeclared_clis: ["+918012345678"],
        applies: true,
        enforced_from: "2026-12-01",
        enforced: true,
        blocker: { rule: "a2p_declaration_missing", reason: "Confirm your calling numbers to place calls." },
        attestation_version: 2,
        attestation_text: "We call only from these numbers.",
        attestation_sha256: "d".repeat(64),
      },
      [`POST ${CALLING_NUMBERS_PATH}`]: { recorded: true },
    });
    fireEvent.change(await screen.findByPlaceholderText("98765 43210"), { target: { value: "9876543210" } });
    const call = screen.getByRole("button", { name: "Call me" });
    expect(call.getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(screen.getByRole("checkbox", { name: /This number is my own/ }));
    await act(async () => {
      fireEvent.click(call);
    });
    const dialog = await screen.findByRole("dialog", { name: "Confirm your calling numbers first" });
    expect(await within(dialog).findByText("+91 80123 45678")).toBeTruthy();
    await acceptInDialog("Confirm your calling numbers first", [/We call only from these numbers/]);
    await waitFor(() => expect(posts(page.calls, "/v1/inbound-lines/line-1/test-call")).toHaveLength(2));
    expect(JSON.parse(posts(page.calls, CALLING_NUMBERS_PATH)[0].body ?? "{}")).toEqual({
      declared_clis: ["+918012345678"],
      attestation_version: 2,
      attestation_sha256: "d".repeat(64),
      withdraw: false,
    });
  });
});

function SwitchOn() {
  const { session } = useClientRealm();
  const move = useAgentLifecycle(session, "agent-1");
  const feedback = useActionFeedback(move, { errorDisplay: "inline" });
  return (
    <ActionButton status={feedback.status} onClick={() => feedback.run("activate")}>
      Switch on
    </ActionButton>
  );
}

function Launch() {
  const { session } = useClientRealm();
  const launch = useLaunchCampaign(session, "camp-1");
  const feedback = useActionFeedback(launch, { errorDisplay: "toast" });
  return (
    <ActionButton status={feedback.status} onClick={() => feedback.run(undefined)}>
      Launch
    </ActionButton>
  );
}

const AGREEMENTS_PROBLEM = problem(409, {
  type: "https://calevate.tech/problems/agreements_not_accepted",
  title: "We could not complete that",
  detail: "This account has not accepted its agreements, so its agents cannot be published.",
  kind: "conflict",
});

describe("a publish or launch refused for paperwork, through the feedback every action uses", () => {
  it("switching an agent on accepts the agreements in place and switches it on again", async () => {
    const page = await renderClientPage(<SwitchOn />, {
      "/v1/me": OWNER_ME,
      "POST /v1/agents/agent-1/activate": inTurn(AGREEMENTS_PROBLEM, { status: "live" }),
      "/v1/legal/readiness": AGREEMENTS_DUE,
      "POST /v1/legal/acceptances": LEGAL_READY,
    });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Switch on" }));
    });
    await acceptInDialog("Accept the agreements first", [/I accept/]);
    await waitFor(() => expect(posts(page.calls, "/v1/agents/agent-1/activate")).toHaveLength(2));
  });

  it("a launch refused for the pledge among other things asks only the pledge, then launches again", async () => {
    const page = await renderClientPage(<Launch />, {
      "/v1/me": OWNER_ME,
      "POST /v1/campaigns/camp-1/launch": inTurn(
        problem(422, {
          type: "https://calevate.tech/problems/campaign_launch_blocked",
          title: "Campaign cannot launch",
          detail: "One or more launch requirements are not met.",
          kind: "business_rule",
          fields: [{ field: "outbound_pledge_outdated", rule: "outbound_pledge_outdated", message: "Updated." }],
        }),
        { status: "running" },
      ),
      "/v1/legal/readiness": LEGAL_READY,
      "GET /v1/compliance/outbound-pledge": PLEDGE_DUE,
      "POST /v1/compliance/outbound-pledge": PLEDGE_TAKEN,
    });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Launch" }));
    });
    await acceptInDialog("Take the no-cold-calls pledge first", [/I take the no-cold-calls pledge/]);
    await waitFor(() => expect(posts(page.calls, "/v1/campaigns/camp-1/launch")).toHaveLength(2));
  });
});

describe("someone who cannot accept", () => {
  it("is told only the owner can, and whom to ask, with nothing to press or follow", async () => {
    const page = await renderClientPage(<SwitchOn />, {
      "/v1/me": { ...OWNER_ME, role: "staff", permissions: ["org:read", "agents:write"] },
      "POST /v1/agents/agent-1/activate": AGREEMENTS_PROBLEM,
      "/v1/legal/readiness": { ...AGREEMENTS_DUE, can_accept: false, can_accept_reason: "Only the account owner can." },
      "/v1/members": [
        { id: "u1", name: "Asha Rao", role: "owner" },
        { id: "u2", name: "Ravi", role: "staff" },
      ],
    });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Switch on" }));
    });
    const dialog = await screen.findByRole("dialog", { name: "Accept the agreements first" });
    expect(await within(dialog).findByText("Only the account owner can accept this. Ask Asha Rao.")).toBeTruthy();
    expect(within(dialog).queryByRole("checkbox")).toBeNull();
    expect(within(dialog).queryByRole("link")).toBeNull();
    expect(within(dialog).queryByRole("button", { name: /Accept/ })).toBeNull();
    expect(posts(page.calls, "/v1/legal/acceptances")).toHaveLength(0);
  });
});

describe("Make a call", () => {
  it("accepts the agreements in place when a call is refused for them, then asks for it again", async () => {
    window.history.replaceState(null, "", "/c/acme/make-a-call");
    const page = await renderClientPage(<MakeCallPage />, {
      "/v1/me": { ...OWNER_ME, permissions: [...OWNER_ME.permissions, "leads:write", "leads:dispatch"] },
      "/v1/agents": [AGENT],
      "/v1/calls?placed_by_person=true&limit=10&test_calls=false": [],
      "/v1/callbacks?limit=200&open_only=true&booked_by_person=true": [],
      "POST /v1/one-calls": inTurn(
        { status: "blocked", blocked_rule: "agreements_not_accepted", blocked_reason: "Not accepted yet." },
        { status: "queued", call_id: "call-9", lead_id: "lead-9" },
      ),
      "/v1/calls/live?ids=call-9": [{ id: "call-9", status: "ringing", status_source: "engine", live_state: "live" }],
      "/v1/legal/readiness": AGREEMENTS_DUE,
      "POST /v1/legal/acceptances": LEGAL_READY,
    });
    fireEvent.change(await screen.findByLabelText("Phone number"), { target: { value: "9876543210" } });
    fireEvent.change(screen.getByLabelText("Why are you calling?"), { target: { value: "Confirm the visit" } });
    fireEvent.click(screen.getByRole("button", { name: "Call now" }));
    await acceptInDialog("Accept the agreements first", [/I accept/]);
    await screen.findByRole("region", { name: "This call" });
    const sent = posts(page.calls, "/v1/one-calls").map((c) => JSON.parse(c.body ?? "{}"));
    expect(sent).toHaveLength(2);
    expect(sent[1]).toEqual(sent[0]);
  });
});
