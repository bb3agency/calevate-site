import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ActionReceipt } from "@/components/copilot/ActionReceipt";
import { ToastProvider } from "@/components/arc/toast";
import { useClientSession } from "@/lib/api/session";
import type { CopilotAction } from "@/lib/copilot/types";

import { renderClientPage } from "./harness";

function Receipt({ action }: { action: CopilotAction }) {
  const session = useClientSession();
  return (
    <ToastProvider>
      <ActionReceipt action={action} session={session} realm="client" />
    </ToastProvider>
  );
}

const WON: CopilotAction = {
  tool: "lead_set_status",
  title: "Change this lead's stage",
  detail: "The lead is now Won.",
  object_type: "lead",
  object_id: "0192f0aa-0000-7000-8000-0000000000b1",
  applied: false,
  reversal: "Undo puts it back.",
  where: "on the Leads screen",
  action_id: "0192f0aa-0000-7000-8000-0000000000a1",
  undoable_until: new Date(Date.now() + 60 * 60 * 1000).toISOString(),
};

describe("a receipt for a question asked again", () => {
  it("offers the first change's Undo while its window lasts", async () => {
    await renderClientPage(<Receipt action={WON} />, {});
    expect(await screen.findByRole("button", { name: /Undo — / })).toBeTruthy();
    expect(screen.getByText("Already done")).toBeTruthy();
  });

  it("offers no Undo for a change that moved nothing", async () => {
    await renderClientPage(<Receipt action={{ ...WON, undoable_until: null }} />, {});
    await screen.findByText("Already done");
    expect(screen.queryByRole("button", { name: /Undo — / })).toBeNull();
  });
});
