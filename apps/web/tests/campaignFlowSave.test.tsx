import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { CampaignWorkspace } from "@/app/c/[slug]/campaigns/CampaignWorkspace";
import { ToastProvider } from "@/components/arc/toast";
import { ScriptNeedsFix } from "@/components/scriptChecks/ScriptNeedsFix";
import { EMPTY_SCRIPT, type CallScript, type ConversationStage } from "@/lib/api/script";

import {
  FIXTURE_AGENT_ID,
  FIXTURE_CAMPAIGN_ID,
  scriptVersionsFixture,
  settingsFixture,
  workspaceFixture,
} from "./campaignFixtures";
import { noReply, problem, renderClientPage, type Routes } from "./harness";

/**
 * Save flow says whether it worked (founder, 25 Nov 2026). The server tidies what it stores
 * (a way out written in words becomes a branch), so the saved script differs from the draft
 * sent; the Save bar must still clear, and a refusal must show beside the button.
 */

const base = `/v1/campaigns/${FIXTURE_CAMPAIGN_ID}`;

const stage = (over: Partial<ConversationStage> = {}): ConversationStage => ({
  id: "login",
  name: "Login",
  mode: "guide",
  instruction: "Ask them to log in. If they cannot, offer to call back.",
  sounds_like: "",
  branches: [],
  otherwise: "",
  collect: [],
  procedure: [],
  position: null,
  step: 1,
  scripts: {},
  qa: [],
  coaching: [],
  ...over,
});

const SCRIPT: CallScript = {
  ...EMPTY_SCRIPT,
  schema_version: 2,
  opening_line: "Hello, this is the shop.",
  stages: [stage(), stage({ id: "close", name: "Close", instruction: "Thank them.", step: 2 })],
};

const routes = (put: unknown): Routes => ({
  [`${base}/workspace`]: workspaceFixture({ script: SCRIPT }),
  [`${base}/settings`]: settingsFixture(),
  [`${base}/script/versions`]: scriptVersionsFixture(),
  [`${base}/script/checks`]: { findings: [], blocks_live: false },
  "/v1/kb/notes": { notes: [] },
  "/v1/kb/uploads": [],
  "/v1/agents": [],
  "/v1/me": noReply(),
  [`/v1/agents/${FIXTURE_AGENT_ID}/script`]: noReply(),
  [`PUT ${base}/script`]: put,
});

const editOutcome = async () => {
  const box = (await screen.findByLabelText("Done when…, step 1")) as HTMLTextAreaElement;
  fireEvent.change(box, { target: { value: "The person is logged in." } });
};

describe("Save flow", () => {
  it("clears the unsaved changes and says Saved when the server stores a tidied script", async () => {
    const tidied: CallScript = {
      ...SCRIPT,
      step_outcomes: [{ step: 1, outcome: "The person is logged in." }],
      stages: [
        stage({ branches: [{ when: "They cannot", target: "callback" }] }),
        ...SCRIPT.stages.slice(1),
      ],
    };
    const view = await renderClientPage(
      <ToastProvider>{<CampaignWorkspace campaignId={FIXTURE_CAMPAIGN_ID} canWrite />}</ToastProvider>,
      routes(workspaceFixture({ script: tidied })),
    );
    await editOutcome();
    fireEvent.click(screen.getByRole("button", { name: "Save flow" }));
    await waitFor(() => expect(view.calls.some((c) => c.method === "PUT")).toBe(true));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Save flow" })).toBeNull());
    expect(await screen.findByText("Saved")).toBeTruthy();
  });

  it("keeps the changes and shows why beside the button when the save is refused", async () => {
    await renderClientPage(
      <ToastProvider>{<CampaignWorkspace campaignId={FIXTURE_CAMPAIGN_ID} canWrite />}</ToastProvider>,
      routes(problem(409, { title: "The script changed meanwhile", detail: "Reload to see it." })),
    );
    await editOutcome();
    fireEvent.click(screen.getByRole("button", { name: "Save flow" }));
    expect(await screen.findAllByText("The script changed meanwhile")).not.toHaveLength(0);
    expect(screen.getByRole("button", { name: "Save flow" })).toBeTruthy();
  });

  it("sends the script it was edited from and its digest", async () => {
    const view = await renderClientPage(
      <ToastProvider>{<CampaignWorkspace campaignId={FIXTURE_CAMPAIGN_ID} canWrite />}</ToastProvider>,
      {
        ...routes(workspaceFixture({ script: SCRIPT, script_digest: "digest-saved" })),
        [`${base}/workspace`]: workspaceFixture({ script: SCRIPT, script_digest: "digest-opened" }),
      },
    );
    await editOutcome();
    fireEvent.click(screen.getByRole("button", { name: "Save flow" }));
    const put = await waitFor(() => {
      const call = view.calls.find((c) => c.method === "PUT");
      expect(call).toBeDefined();
      return JSON.parse(call?.body ?? "{}") as { expected_digest?: string; edited_from?: CallScript };
    });
    expect(put.expected_digest).toBe("digest-opened");
    expect(put.edited_from).toEqual(SCRIPT);
  });

  it("offers Reload on a stale save, which reads the script again and drops the edits", async () => {
    const view = await renderClientPage(
      <ToastProvider>{<CampaignWorkspace campaignId={FIXTURE_CAMPAIGN_ID} canWrite />}</ToastProvider>,
      routes(
        problem(409, {
          type: "https://calevate.tech/problems/script_changed_elsewhere",
          title: "We could not complete that",
          status: 409,
          detail: "Someone else changed this script after you opened it.",
          remediation: "Reload to see their version, then make your change again.",
        }),
      ),
    );
    await editOutcome();
    fireEvent.click(screen.getByRole("button", { name: "Save flow" }));
    const reload = await screen.findByRole("button", { name: "Reload the script" });
    const reads = () => view.calls.filter((c) => c.method === "GET" && c.path === `${base}/workspace`).length;
    await waitFor(() => expect(reads()).toBeGreaterThan(1));
    const before = reads();
    fireEvent.click(reload);
    await waitFor(() => expect(reads()).toBeGreaterThan(before));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Save flow" })).toBeNull());
    expect(screen.queryByText("Someone else changed this script after you opened it.")).toBeNull();
  });
});

describe("Show me on the compliance check's script line (C13-a)", () => {
  const opening = {
    check: "opening_missing",
    path: "opening_line",
    stage_id: null,
    message: "The opening line is missing.",
    detail: "The opening line is missing.",
    line: null,
    severity: "block" as const,
  };

  const render = (finding: typeof opening) =>
    renderClientPage(
      <ToastProvider>
        <ScriptNeedsFix holder={{ kind: "campaign", id: FIXTURE_CAMPAIGN_ID }} canWrite />
        <CampaignWorkspace campaignId={FIXTURE_CAMPAIGN_ID} canWrite />
      </ToastProvider>,
      {
        ...routes(workspaceFixture({ script: SCRIPT })),
        [`${base}/script/checks`]: { findings: [finding], blocks_live: true },
      },
    );

  it("opens the folded Script section on the opening the line is about", async () => {
    await render(opening);
    const fold = await screen.findByRole("button", { name: "Script" });
    fireEvent.click(fold);
    expect(fold.getAttribute("aria-expanded")).toBe("false");
    const show = await screen.findByRole("button", { name: "Show me" });
    await waitFor(() => expect((show as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(show);
    expect(fold.getAttribute("aria-expanded")).toBe("true");
    await waitFor(() =>
      expect(
        within(screen.getByRole("region", { name: "First thing it says" })).getByRole("button", { expanded: true }),
      ).toBeTruthy(),
    );
  });

  it("opens Edit script on a part the flow does not hold", async () => {
    await render({ ...opening, check: "textbook_words", path: "faqs.0.answer", message: "Uses a textbook word." });
    const show = await screen.findByRole("button", { name: "Show me" });
    await waitFor(() => expect((show as HTMLButtonElement).disabled).toBe(false));
    expect(screen.getByRole("button", { name: "Edit script" })).toBeTruthy();
    fireEvent.click(show);
    await waitFor(() => expect(screen.queryByRole("button", { name: "Edit script" })).toBeNull());
  });
});
