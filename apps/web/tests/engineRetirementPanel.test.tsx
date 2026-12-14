import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ADMIN_ME_PATH, type AdminMe } from "@/app/admin/access";
import { EngineRetirementPanel } from "@/app/admin/tenants/[tenantId]/agents/EngineRetirementPanel";
import { retirementPath, type AgentRetirement } from "@/lib/api/engineRetirement";

import { problem, renderAdminPage } from "./harness";

const TENANT = "0192f0aa-7777-7000-8000-0000000000c7";
const PATH = retirementPath(TENANT);
const ME: AdminMe = {
  user_id: "admin-1",
  realm: "admin",
  role: "operator",
  permissions: ["admin:tenants"],
};
const NAMES: Record<string, string> = { a1: "Reception", a2: "Sales", a3: "Renewals", a4: "Support" };

function agent(over: Partial<AgentRetirement>): AgentRetirement {
  return { agent_id: "a1", outcome: "adopted_line", holder_id: null, reason: null, experiments_concluded: [], ...over };
}

/** Answers a check with `planned` and a run with `done`: the agents, or a refusal. */
function show(
  planned: AgentRetirement[],
  done: { agents: AgentRetirement[] } | { refused: unknown } = { agents: planned },
) {
  const answer = (dry: boolean, agents: AgentRetirement[]) => ({ tenant_id: TENANT, dry_run: dry, agents });
  return renderAdminPage(
    <EngineRetirementPanel tenantId={TENANT} nameOf={(id) => NAMES[id] ?? "A removed agent"} />,
    {
      [ADMIN_ME_PATH]: ME,
      [`POST ${PATH}`]: (call: { body?: string | null }) =>
        (JSON.parse(call.body ?? "{}") as { dry_run: boolean }).dry_run
          ? answer(true, planned)
          : "refused" in done
            ? done.refused
            : answer(false, done.agents),
    },
  );
}

async function check() {
  const button = (await screen.findByRole("button", { name: /Check what would move|Checked/ })) as HTMLButtonElement;
  await waitFor(() => expect(button.disabled).toBe(false));
  fireEvent.click(button);
}

describe("moving a client's agents onto their lines and campaigns", () => {
  it("checks first, changing nothing, and says what each agent would do and why", async () => {
    const { calls } = show([
      agent({ experiments_concluded: ["e1"] }),
      agent({ agent_id: "a2", outcome: "held", reason: "several_uses" }),
      agent({ agent_id: "a3", outcome: "waiting", reason: "platform_maintenance" }),
      agent({ agent_id: "gone", outcome: "retired" }),
    ]);
    await check();

    const list = await screen.findByRole("list", { name: "What would move" });
    expect(within(list).getByText("Reception")).toBeTruthy();
    expect(within(list).getByText("Would move to its inbound line")).toBeTruthy();
    expect(within(list).getByText("Its running script test would end first.")).toBeTruthy();
    expect(within(list).getByText(/More than one line or campaign uses it/)).toBeTruthy();
    // A refusal's own code, where there are no words for it.
    expect(within(list).getByText("It could not be moved (platform_maintenance).")).toBeTruthy();
    expect(within(list).getByText("A removed agent")).toBeTruthy();
    const posts = calls.filter((call) => call.method === "POST");
    expect(posts.map((call) => JSON.parse(call.body!))).toEqual([{ dry_run: true }]);
  });

  it("moves them only on the confirmation, bound to this client", async () => {
    const { calls } = show([agent({ experiments_concluded: ["e1"] })]);
    await check();
    fireEvent.click(await screen.findByRole("button", { name: "Move them" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Move them" }));

    const moved = await screen.findByRole("list", { name: "What moved" });
    expect(within(moved).getByText("Moved to its inbound line")).toBeTruthy();
    expect(within(moved).getByText("Its running script test was ended.")).toBeTruthy();
    const run = calls.filter((call) => call.method === "POST").at(-1)!;
    expect(JSON.parse(run.body!)).toEqual({ dry_run: false });
    expect(run.headers["X-Confirm-Action"]).toBe(`retire_agent_engine_agents:${TENANT}`);
    // Done: the run is not offered again until the next check.
    expect(screen.queryByRole("button", { name: "Move them" })).toBeNull();
    await check();
    expect(await screen.findByRole("list", { name: "What would move" })).toBeTruthy();
  });

  it("keeps the refusal in the dialog, and lets it go with the dialog", async () => {
    show(
      [agent({ outcome: "adopted_campaign" })],
      { refused: problem(422, { title: "Agents still get a calling setup of their own when they are published." }) },
    );
    await check();
    fireEvent.click(await screen.findByRole("button", { name: "Move them" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Move them" }));
    expect(await within(dialog).findByText(/still get a calling setup of their own/)).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByText(/still get a calling setup of their own/)).toBeNull());
    expect(screen.getByRole("list", { name: "What would move" })).toBeTruthy();
  });

  it("offers no move when there is nothing to move", async () => {
    show([]);
    await check();
    expect(await screen.findByText(/There is nothing to move/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Move them" })).toBeNull();
  });

  it("offers no move when every agent would be left as it is", async () => {
    show([agent({ outcome: "held", reason: "number_without_line" })]);
    await check();
    expect(await screen.findByText(/A number rings it directly/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Move them" })).toBeNull();
  });

  it("shows a refused check as a refusal", async () => {
    renderAdminPage(<EngineRetirementPanel tenantId={TENANT} nameOf={() => "x"} />, {
      [ADMIN_ME_PATH]: ME,
      [`POST ${PATH}`]: problem(503, { title: "Unavailable" }),
    });
    await check();
    expect(await screen.findByRole("alert")).toBeTruthy();
  });
});
