import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ADMIN_ME_PATH, type AdminMe } from "@/app/admin/access";
import CallMistakesPage from "@/app/admin/ops/call-mistakes/page";
import { ListeningSection } from "@/app/admin/ops/how-agents-speak/ListeningSection";
import { CallLinesPanel } from "@/app/admin/tenants/[tenantId]/numbers/CallLinesPanel";
import { ToastProvider } from "@/components/arc/toast";
import {
  FLEET_FIXES_LIMIT,
  FLEET_FIXES_PATH,
  FLEET_SPEECH_HEALS_PATH,
  PLATFORM_MISTAKES_PATH,
  mistakeFixedPath,
} from "@/lib/api/callMistakes";
import { CALL_WORDS_PATH } from "@/lib/api/callWords";

import { CALL_WORDS, PRICING_DETAIL } from "./fixtures/callWords";
import { renderAdminPage } from "./harness";

/**
 * A dialog that closes itself on success unmounts before `useActionFeedback`'s effect can
 * see the outcome, so a success toast promised by the screen is only raised when the write
 * is started through `run` (feedback.tsx, `viaRun`). These dialogs promised a toast and
 * started the write with `mutate(..., { onSuccess: onClose })`, so the operator saw the
 * dialog vanish and nothing said the write landed.
 */

const OPERATOR: AdminMe = {
  realm: "admin",
  user_id: "0192f0aa-7777-7000-8000-00000000ad09",
  role: "superadmin",
  permissions: ["org:read", "ops:manage", "admin:tenants"],
};

describe("an admin dialog that closes on success still says it worked", () => {
  it("Ops > Call mistakes: a noted change toasts after the dialog closes", async () => {
    renderAdminPage(<ToastProvider>{<CallMistakesPage />}</ToastProvider>, {
      [ADMIN_ME_PATH]: OPERATOR,
      [PLATFORM_MISTAKES_PATH]: {
        window_days: 30,
        engine: "pipecat",
        engine_label: "Our own call loop",
        checked_calls: 9,
        first_call_at: "2026-12-12T10:00:00Z",
        last_call_at: "2026-12-18T10:00:00Z",
        enough_calls: 20,
        items: [
          {
            kind: "said_again",
            label: "Said the same line again",
            instead: "Ask once in other words.",
            state: "reaching",
            calls: 4,
            per_100_calls: 44.4,
            accounts: 1,
            stopped: 0,
            clean_calls: 0,
            last_seen_at: "2026-12-18T10:00:00Z",
            example: null,
            earlier_calls: 0,
            earlier_example: null,
            fixed_in: "agent",
            drafts: 0,
            drafts_waiting: 0,
            agent_rules: 0,
            agent_rules_out: 0,
            item_opened_at: null,
            rule: "",
            note: null,
            noted_at: null,
            noted_by: null,
          },
        ],
      },
      [`${FLEET_FIXES_PATH}?limit=${FLEET_FIXES_LIMIT + 1}`]: { window_days: 30, items: [] },
      [`${FLEET_SPEECH_HEALS_PATH}?limit=${FLEET_FIXES_LIMIT + 1}`]: { window_days: 30, items: [] },
      [`POST ${mistakeFixedPath("said_again")}`]: { kind: "said_again", fixed_at: "2026-11-01T10:00:00Z" },
    });
    fireEvent.click(await screen.findByRole("button", { name: "Note a change: Said the same line again", hidden: true }));
    const dialog = screen.getByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("What changed"), { target: { value: "Rephrase rule added." } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save note" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(await screen.findByText("Change noted")).toBeTruthy();
  });

  it("How agents speak: a saved word list toasts after the editor closes", async () => {
    const PRICING = `${CALL_WORDS_PATH}/detection.topic.pricing`;
    renderAdminPage(<ToastProvider>{<ListeningSection enabled />}</ToastProvider>, {
      [ADMIN_ME_PATH]: OPERATOR,
      [CALL_WORDS_PATH]: CALL_WORDS,
      [PRICING]: PRICING_DETAIL,
      [`PUT ${PRICING}`]: PRICING_DETAIL,
    });
    await screen.findByText("1 list needs your words");
    fireEvent.change(screen.getByLabelText("Show"), { target: { value: "all" } });
    fireEvent.click(screen.getByRole("button", { name: "Edit: topic pricing" }));
    fireEvent.change(screen.getByLabelText(/^Words/), { target: { value: "price\ncost" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByLabelText(/^Words/)).toBeNull());
    expect(await screen.findByText("Saved")).toBeTruthy();
  });

  it("Client > Numbers: declining a calls-at-once request toasts after the dialog closes", async () => {
    const PATH = "/v1/admin/organizations/t1/call-lines";
    const asked = {
      id: "r1",
      requested_by: "Asha",
      lines_at_request: 2,
      wanted_lines: 4,
      note: "Festival rush",
      created_at: "2026-11-05T06:30:00Z",
    };
    renderAdminPage(<ToastProvider>{<CallLinesPanel tenantId="t1" canWrite />}</ToastProvider>, {
      [PATH]: {
        call_lines: 2,
        call_lines_chosen: null,
        source: "platform",
        on_trial: false,
        min_lines: 1,
        max_lines: 50,
        paid_default: 2,
        trial_default: 1,
        account_ceiling: 20,
        lines_elsewhere_at_most: 14,
        open_request: asked,
      },
      [`POST ${PATH}/requests/r1/decline`]: { ...asked, status: "declined" },
    });
    fireEvent.click(await screen.findByRole("button", { name: "Decline" }));
    const dialog = await screen.findByRole("dialog", { name: "Decline the request" });
    fireEvent.change(within(dialog).getByRole("textbox", { name: /Why/ }), { target: { value: "Let's talk first." } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Decline" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(await screen.findByText("Declined. The client is told.")).toBeTruthy();
  });
});
