import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { AskAssistant } from "@/components/copilot/AskAssistant";
import { ClientCopilotDock } from "@/components/copilot/CopilotDock";
import { ApprovalsInbox } from "@/components/copilot/workspace/ApprovalsInbox";
import { ActivityLog } from "@/components/copilot/workspace/ActivityLog";
import { Routines } from "@/components/copilot/workspace/Routines";
import { ToastProvider } from "@/components/arc/toast";
import { useClientSession } from "@/lib/api/session";
import { useCopilotSurface } from "@/lib/copilot/registry";
import { selectionFact, selectionSummary, MAX_SELECTED_IDS } from "@/lib/copilot/selection";
import { noFill } from "@/lib/copilot/types";
import { clockWords } from "@/lib/clock";
import { scheduleWords } from "@/lib/copilot/workspace";

import { expectNoA11yViolations } from "./a11y";
import {
  DONE_ACTION,
  PENDING_APPROVAL,
  PREVIEW,
  REFUSED_ACTION,
  ROUTINE_ON,
  RUNNING_JOB,
  workspaceRoutes,
} from "./copilotWorkspaceFixture";
import { JobCard } from "@/components/copilot/JobCard";
import { QueryClient } from "@tanstack/react-query";

import { NeverAnswers, NoReply, renderClientPage, type ApiCall } from "./harness";
import { PLAN_ID, planFixture } from "./planFixture";
import { TasksList } from "@/components/copilot/workspace/TasksList";

function posted(calls: ApiCall[], path: string): ApiCall[] {
  return calls.filter((call) => call.method === "POST" && call.path === path);
}

/** A screen that declares two ticked leads, the way the leads table does. */
function LeadsLike() {
  useCopilotSurface({
    route: "/c/acme/leads",
    title: "Leads",
    realm: "client",
    fields: [],
    facts: [selectionFact("Leads ticked (lead ids)", ["lead-1", "lead-2"], false)],
    apply: noFill,
  });
  return <AskAssistant prompt="Summarise the leads I've ticked." />;
}

describe("the words the workspace uses", () => {
  it("says a schedule the way a person would", () => {
    expect(scheduleWords({ days: ["mon", "tue", "wed", "thu", "fri"], time: "09:30" })).toBe(
      "Weekdays at 9:30am",
    );
    expect(scheduleWords({ days: ["fri"], time: "17:00" })).toBe("Every Friday at 5pm");
    expect(
      scheduleWords({ days: ["mon", "tue", "wed", "thu", "fri", "sat", "sun"], time: "00:05" }),
    ).toBe("Every day at 12:05am");
    expect(scheduleWords({ days: ["sat", "sun"], time: "12:00" })).toBe("Weekends at 12pm");
    expect(scheduleWords({ days: ["mon", "thu"], time: "10:00" })).toBe("Mon, Thu at 10am");
    expect(clockWords("nonsense")).toBe("nonsense");
  });

  it("sends selected ids, bounded, and names the selection without them", () => {
    const many = Array.from({ length: MAX_SELECTED_IDS + 5 }, (_, i) => `id-${i}`);
    const fact = selectionFact("Leads ticked", many, false);
    expect(fact.value.startsWith(`${many.length} selected (first ${MAX_SELECTED_IDS}):`)).toBe(true);
    expect(fact.value).not.toContain(`id-${MAX_SELECTED_IDS}`);
    const surface = { route: "/", title: "", realm: "client" as const, fields: [], apply: noFill };
    expect(selectionSummary({ ...surface, facts: [fact] })).toBe(`${many.length} selected`);
    expect(selectionSummary({ ...surface, facts: [selectionFact("x", [], false)] })).toBeNull();
    expect(selectionSummary({ ...surface, facts: [selectionFact("x", [], true)] })).toBe(
      "Everything these filters match",
    );
  });
});

describe("the side panel", () => {
  it("opens from a 'Let Pip do this' button with the request written but NOT sent", async () => {
    const view = await renderClientPage(
      <>
        <ClientCopilotDock />
        <LeadsLike />
      </>,
      { "/v1/copilot/conversation?limit=50": { turns: [], has_more: false } },
    );
    fireEvent.click(
      screen.getByRole("button", {
        name: "Let Pip do this: Summarise the leads I've ticked.",
      }),
    );
    const panel = await screen.findByRole("dialog");
    const box = within(panel).getByRole("textbox");
    await waitFor(() => expect((box as HTMLTextAreaElement).value).toBe("Summarise the leads I've ticked."));
    // It is told what is selected, in words, so "these" has a referent.
    expect(within(panel).getByText("Using: 2 selected")).toBeTruthy();
    // A button never spends the allowance: nothing was asked.
    expect(view.calls.some((call) => call.path.startsWith("/v1/copilot/ask"))).toBe(false);
    await expectNoA11yViolations(view.container.ownerDocument.body, "the side panel");

    // Escape closes it and hands the keyboard back.
    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
});

function WithSession({ children }: { children: (session: ReturnType<typeof useClientSession>) => React.ReactNode }) {
  return <ToastProvider>{children(useClientSession())}</ToastProvider>;
}

describe("the Approvals inbox", () => {
  it("shows what approving would change before the button that does it", async () => {
    const view = await renderClientPage(
      <WithSession>{(session) => <ApprovalsInbox session={session} />}</WithSession>,
      {
        ...workspaceRoutes(),
        [`/v1/copilot/approvals/${PENDING_APPROVAL.id}/preview`]: PREVIEW,
        [`POST /v1/copilot/approvals/${PENDING_APPROVAL.id}/approve`]: {
          tool: "dnc_add",
          object_type: "lead",
          object_id: "x",
          applied: true,
          detail: "Added to your do-not-call list.",
        },
      },
    );
    const row = await screen.findByRole("button", { name: /do-not-call list so no campaign/ });
    // Approve is not offered until the fresh reading has arrived.
    fireEvent.click(row);
    const approve = await screen.findByRole("button", { name: "Approve" });
    await screen.findByText("Never called again");
    expect(screen.getByText("Nothing")).toBeTruthy();
    expect(screen.getByText(/needs the owner/)).toBeTruthy();
    await waitFor(() => expect(approve).toHaveProperty("disabled", false));
    await expectNoA11yViolations(view.container, "the approvals inbox, open");
    await act(async () => {
      fireEvent.click(approve);
    });
    await waitFor(() =>
      expect(
        posted(view.calls, `/v1/copilot/approvals/${PENDING_APPROVAL.id}/approve`),
      ).toHaveLength(1),
    );
  });

  it("does not offer Approve when the step no longer applies", async () => {
    await renderClientPage(
      <WithSession>{(session) => <ApprovalsInbox session={session} />}</WithSession>,
      {
        ...workspaceRoutes(),
        [`/v1/copilot/approvals/${PENDING_APPROVAL.id}/preview`]: {
          ...PREVIEW,
          title: "This no longer applies",
          still_applies: false,
          refusal: "That lead has been deleted.",
        },
      },
    );
    fireEvent.click(await screen.findByRole("button", { name: /do-not-call list so no campaign/ }));
    await screen.findByText("That lead has been deleted.");
    expect(screen.getByRole("button", { name: "Approve" })).toHaveProperty("disabled", true);
    expect(screen.getByRole("button", { name: "Decline" })).toHaveProperty("disabled", false);
  });
});

describe("a background job card in the panel", () => {
  it("offers Stop while the job runs, posts it, and shows the job cancelled", async () => {
    let cancelled = false;
    const jobPath = `/v1/copilot/jobs/${RUNNING_JOB.id}`;
    const view = await renderClientPage(
      <WithSession>
        {(session) => (
          <JobCard
            session={session}
            job={{ job_id: RUNNING_JOB.id, status: "running", goal: RUNNING_JOB.goal, detail: "" }}
          />
        )}
      </WithSession>,
      {
        ...workspaceRoutes(),
        [`GET ${jobPath}`]: () =>
          cancelled ? { ...RUNNING_JOB, status: "cancelled" } : RUNNING_JOB,
        [`POST ${jobPath}/cancel`]: () => {
          cancelled = true;
          return { ...RUNNING_JOB, status: "cancelled" };
        },
      },
    );
    await screen.findByText("Working on it");
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    });
    expect(posted(view.calls, `${jobPath}/cancel`)).toHaveLength(1);
    expect(await screen.findByText("Cancelled")).toBeTruthy();
    await waitFor(() => expect(screen.queryByRole("button", { name: "Stop" })).toBeNull());
  });
});

describe("the activity log", () => {
  it("offers Undo only where the server does, and posts it", async () => {
    const view = await renderClientPage(
      <WithSession>{(session) => <ActivityLog session={session} realm="client" />}</WithSession>,
      {
        ...workspaceRoutes(),
        [`POST /v1/copilot/actions/${DONE_ACTION.id}/undo`]: {
          action_id: DONE_ACTION.id,
          tool: "lead_set_status",
          detail: "The lead is back to New.",
        },
      },
    );
    await screen.findByText(DONE_ACTION.summary as string);
    expect(screen.getByText(REFUSED_ACTION.refusal_reason as string)).toBeTruthy();
    const undos = screen.getAllByRole("button", { name: /^Undo:/ });
    expect(undos).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Show older" })).toBeTruthy();
    expect(screen.getByRole("region", { name: "What Pip did" })).toBeTruthy();
    await act(async () => {
      fireEvent.click(undos[0]);
    });
    expect((await screen.findAllByText("The lead is back to New.")).length).toBeGreaterThan(0);
    expect(posted(view.calls, `/v1/copilot/actions/${DONE_ACTION.id}/undo`)).toHaveLength(1);
  });
});

describe("routines", () => {
  it("creates a routine one question at a time and sends a schedule in order", async () => {
    const view = await renderClientPage(
      <WithSession>{(session) => <Routines session={session} />}</WithSession>,
      {
        ...workspaceRoutes(),
        "POST /v1/copilot/routines": ROUTINE_ON,
      },
    );
    await screen.findByText(ROUTINE_ON.name);
    expect(screen.getByText(/Weekdays at 9:30am/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "New routine" }));
    const drawer = await screen.findByRole("dialog", { name: "New routine" });
    fireEvent.click(within(drawer).getByRole("button", { name: "Friday summary" }));
    fireEvent.click(within(drawer).getByRole("button", { name: "Next" }));
    await within(drawer).findByText("When should it run?");
    // Add Monday to Friday: the wire is Monday-first whatever order it was ticked in.
    fireEvent.click(within(drawer).getByRole("button", { name: "Monday" }));
    fireEvent.click(within(drawer).getByRole("button", { name: "Next" }));
    await within(drawer).findByText(/waits in\s+Approvals/);
    await act(async () => {
      fireEvent.click(within(drawer).getByRole("button", { name: "Add routine" }));
    });
    await waitFor(() => expect(posted(view.calls, "/v1/copilot/routines")).toHaveLength(1));
    const body = JSON.parse(posted(view.calls, "/v1/copilot/routines")[0].body ?? "{}");
    expect(body).toEqual({
      name: "Friday summary",
      instruction:
        "Summarise this week's calls: how many came in, who asked for a call back, and who to call next.",
      schedule: { days: ["mon", "fri"], time: "17:00" },
      enabled: true,
    });
  });

  it("says the routine was added once the drawer has closed", async () => {
    await renderClientPage(
      <ToastProvider>
        <WithSession>{(session) => <Routines session={session} />}</WithSession>
      </ToastProvider>,
      {
        ...workspaceRoutes(),
        "POST /v1/copilot/routines": ROUTINE_ON,
      },
    );
    await screen.findByText(ROUTINE_ON.name);
    fireEvent.click(screen.getByRole("button", { name: "New routine" }));
    const drawer = await screen.findByRole("dialog", { name: "New routine" });
    fireEvent.click(within(drawer).getByRole("button", { name: "Friday summary" }));
    fireEvent.click(within(drawer).getByRole("button", { name: "Next" }));
    await within(drawer).findByText("When should it run?");
    fireEvent.click(within(drawer).getByRole("button", { name: "Next" }));
    await within(drawer).findByText(/waits in\s+Approvals/);
    await act(async () => {
      fireEvent.click(within(drawer).getByRole("button", { name: "Add routine" }));
    });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "New routine" })).toBeNull());
    expect(await screen.findByText("Routine added")).toBeTruthy();
  });
});

describe("plans in the workspace (D-893)", () => {
  const STAGED_PLAN = {
    ...PENDING_APPROVAL,
    id: "0192f0aa-0000-7000-8000-00000000a0f1",
    tool: "leads_bulk_update",
    summary: "Set 140 leads to contacted",
    plan_id: PLAN_ID,
    confirm_action: null,
  };

  it("draws a staged plan as the plan card and approves it through the inbox", async () => {
    const view = await renderClientPage(
      <WithSession>{(session) => <ApprovalsInbox session={session} />}</WithSession>,
      {
        ...workspaceRoutes(),
        "/v1/copilot/approvals": { actions: [STAGED_PLAN], has_more: false },
        [`/v1/copilot/plans/${PLAN_ID}`]: planFixture(),
        [`POST /v1/copilot/approvals/${STAGED_PLAN.id}/approve`]: {
          tool: "leads_bulk_update",
          object_type: "plan",
          object_id: PLAN_ID,
          applied: true,
          detail: "Approved.",
          plan_id: PLAN_ID,
        },
      },
    );
    fireEvent.click(await screen.findByRole("button", { name: /Set 140 leads to contacted/ }));
    const card = await screen.findByRole("region", { name: /Plan: Set 140 leads/ });
    // The preview read is for single steps; a plan is its own preview.
    expect(view.calls.some((call) => call.path.endsWith("/preview"))).toBe(false);
    expect(screen.getByRole("button", { name: "Decline" })).toBeTruthy();
    // ONE way to say no in the inbox (audit 8 Nov W4-10): the plan card's own Cancel
    // cancelled the plan, left the approval waiting, and the inbox then said "Approved".
    expect(within(card).queryByRole("button", { name: /Cancel — / })).toBeNull();
    await expectNoA11yViolations(view.container, "the approvals inbox, a staged plan");
    fireEvent.click(within(card).getByRole("button", { name: /Approve — / }));
    await waitFor(() =>
      expect(posted(view.calls, `/v1/copilot/approvals/${STAGED_PLAN.id}/approve`)).toHaveLength(1),
    );
    expect(posted(view.calls, `/v1/copilot/plans/${PLAN_ID}/approve`)).toHaveLength(0);
  });

  it("says nothing ran when the server did not run the staged plan", async () => {
    await renderClientPage(
      <WithSession>{(session) => <ApprovalsInbox session={session} />}</WithSession>,
      {
        ...workspaceRoutes(),
        "/v1/copilot/approvals": { actions: [STAGED_PLAN], has_more: false },
        [`/v1/copilot/plans/${PLAN_ID}`]: planFixture(),
        [`POST /v1/copilot/approvals/${STAGED_PLAN.id}/approve`]: {
          tool: "leads_bulk_update",
          object_type: "plan",
          object_id: PLAN_ID,
          applied: false,
          detail: "That plan was stopped, so nothing was run.",
          plan_id: null,
        },
      },
    );
    fireEvent.click(await screen.findByRole("button", { name: /Set 140 leads to contacted/ }));
    const card = await screen.findByRole("region", { name: /Plan: Set 140 leads/ });
    fireEvent.click(within(card).getByRole("button", { name: /Approve — / }));
    const said = await screen.findByText(/That plan was stopped, so nothing was run\./);
    expect(said.textContent).toMatch(/^Nothing to do\./);
    expect(screen.queryByText(/It is running now/)).toBeNull();
  });

  it("lists recent plans above the background tasks", async () => {
    const view = await renderClientPage(
      <WithSession>
        {(session) => <TasksList session={session} onOpenApprovals={() => undefined} />}
      </WithSession>,
      {
        ...workspaceRoutes(),
        "/v1/copilot/plans?limit=10": {
          plans: [planFixture({ status: "running", can_approve: false, done_count: 70 })],
        },
        [`/v1/copilot/plans/${PLAN_ID}`]: planFixture({
          status: "running",
          can_approve: false,
          done_count: 70,
        }),
      },
    );
    const plans = await screen.findByRole("region", { name: "Plans" });
    expect(await within(plans).findByText("70 of 140 done")).toBeTruthy();
    await expectNoA11yViolations(view.container, "tasks with a running plan");
  });
});

describe("the tasks tab while plans are still arriving (audit 8 Nov W4-09)", () => {
  it("shows it is loading rather than a blank tab", async () => {
    await renderClientPage(
      <WithSession>
        {(session) => <TasksList session={session} onOpenApprovals={() => undefined} />}
      </WithSession>,
      {
        ...workspaceRoutes(),
        "/v1/copilot/jobs": { jobs: [] },
        "/v1/copilot/plans?limit=10": new NeverAnswers(),
      },
    );
    expect(await screen.findByText("Loading plans…")).toBeTruthy();
    expect(screen.queryByText("No tasks yet.")).toBeNull();
  });
});

describe("the tasks tab when one poll fails (audit 10 Nov Y2-05)", () => {
  it("keeps the running task on screen rather than replacing the whole tab with a failure", async () => {
    const routes: Record<string, unknown> = { ...workspaceRoutes() };
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    await renderClientPage(
      <WithSession>
        {(session) => <TasksList session={session} onOpenApprovals={() => undefined} />}
      </WithSession>,
      routes as Parameters<typeof renderClientPage>[1],
      "acme",
      client,
    );
    expect(await screen.findByText(RUNNING_JOB.goal)).toBeTruthy();

    // The next poll of a running task meets a dropped connection.
    routes["/v1/copilot/jobs"] = new NoReply();
    await act(async () => {
      await client.refetchQueries({ queryKey: ["copilot-jobs"] });
    });
    expect(client.getQueryState(["copilot-jobs", "acme"])?.status).toBe("error");
    await act(async () => {
      await new Promise((settle) => setTimeout(settle, 100));
    });

    expect(screen.getByText(RUNNING_JOB.goal)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Stop" })).toBeTruthy();
  });
});

/** Render a workspace list, let it load, then fail its next poll with a dropped connection. */
async function failNextPoll(
  ui: React.ReactElement,
  extra: Record<string, unknown>,
  route: string,
  queryKey: readonly unknown[],
  loaded: string | RegExp,
) {
  const routes: Record<string, unknown> = { ...workspaceRoutes(), ...extra };
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  await renderClientPage(ui, routes as Parameters<typeof renderClientPage>[1], "acme", client);
  expect((await screen.findAllByText(loaded)).length).toBeGreaterThan(0);
  routes[route] = new NoReply();
  await act(async () => {
    await client.refetchQueries({ queryKey });
  });
  expect(client.getQueryCache().findAll({ queryKey })[0]?.state.status).toBe("error");
  await act(async () => {
    await new Promise((settle) => setTimeout(settle, 100));
  });
}

describe("the other workspace lists when one poll fails (audit 10 Nov Y2-05)", () => {
  it("keeps a running plan on screen", async () => {
    const running = planFixture({ status: "running", can_approve: false, done_count: 70 });
    await failNextPoll(
      <WithSession>
        {(session) => <TasksList session={session} onOpenApprovals={() => undefined} />}
      </WithSession>,
      {
        "/v1/copilot/plans?limit=10": { plans: [running] },
        [`/v1/copilot/plans/${PLAN_ID}`]: running,
      },
      "/v1/copilot/plans?limit=10",
      ["copilot-plans"],
      "70 of 140 done",
    );
    expect(screen.getByRole("region", { name: "Plans" })).toBeTruthy();
  });

  it("keeps the approvals waiting on screen", async () => {
    await failNextPoll(
      <WithSession>{(session) => <ApprovalsInbox session={session} />}</WithSession>,
      {},
      "/v1/copilot/approvals",
      ["copilot-approvals"],
      /do-not-call list so no campaign/,
    );
    expect(screen.getByRole("button", { name: /do-not-call list so no campaign/ })).toBeTruthy();
  });

  it("keeps the activity log on screen", async () => {
    await failNextPoll(
      <WithSession>{(session) => <ActivityLog session={session} realm="client" />}</WithSession>,
      {},
      "/v1/copilot/actions?limit=30",
      ["copilot-actions"],
      DONE_ACTION.summary as string,
    );
    expect(screen.getByText(DONE_ACTION.summary as string)).toBeTruthy();
  });
});
