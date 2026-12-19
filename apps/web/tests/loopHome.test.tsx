import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { LoopHome } from "@/app/admin/ops/engine/[engine]/LoopHome";
import { LOOP_PLACE_PATH, moveLoopConfirmation, type LoopPlaces } from "@/lib/api/loopPlace";

import { LOOP_PLACES, PASSED } from "./fixtures/loopPlaces";
import { problem, renderAdminPage } from "./harness";

/**
 * Where calls go and the one action that moves them (D-1140). `tests/loop_places_test.py` owns what
 * the check asks and what a move writes; here: it cannot be pressed before the check has passed,
 * and what stands in for what is said in words.
 */

const ALLOWED = { allowed: true, refused: false, reason: null } as Parameters<typeof LoopHome>[0]["access"];

function open(places: LoopPlaces, more: Parameters<typeof renderAdminPage>[1] = {}) {
  return renderAdminPage(<LoopHome access={ALLOWED} />, { [LOOP_PLACE_PATH]: places, ...more });
}

function row(name: string): HTMLElement {
  const found = screen.getAllByText(name, { selector: "p" })[0]?.closest("li");
  if (!found) throw new Error(`no row for ${name}`);
  return found;
}

describe("where calls go", () => {
  it("moves them in one action, only after a call nobody is on was let in", async () => {
    const { calls } = open(LOOP_PLACES, {
      [`POST ${LOOP_PLACE_PATH}/check`]: PASSED,
      [`POST ${LOOP_PLACE_PATH}`]: { ...LOOP_PLACES, runs_on: "own_server", next_call: "own_server" },
    });
    expect(within(await screen.findByRole("list")).getByText("Calls go here")).toBeTruthy();
    expect(within(row("Pipecat Cloud")).queryByRole("button", { name: "Move calls here" })).toBeNull();

    fireEvent.click(within(row("Our own server")).getByRole("button", { name: "Move calls here" }));
    const drawer = await screen.findByRole("dialog", { name: "Move calls to our own server" });
    const move = within(drawer).getByRole("button", { name: "Move calls" });
    expect(move).toHaveProperty("disabled", true);
    expect(await within(drawer).findByText("A signed call is let in.")).toBeTruthy();
    fireEvent.change(within(drawer).getByLabelText(/Why/), { target: { value: "going live" } });
    expect(move).toHaveProperty("disabled", false);
    fireEvent.click(move);
    await waitFor(() => {
      const sent = calls.find((call) => call.method === "POST" && call.path === LOOP_PLACE_PATH);
      expect(JSON.parse(sent?.body ?? "null")).toEqual({
        place: "own_server",
        reason: "going live",
        despite_version: false,
      });
      expect(new Headers(sent?.headers).get("X-Confirm-Action")).toBe(moveLoopConfirmation("own_server"));
    });
  });

  it("names the step that failed and does not offer the move", async () => {
    const steps = [...PASSED.steps.slice(0, 3), { step: "secret" as const, ok: false, said: "It holds another secret." }];
    open(LOOP_PLACES, { [`POST ${LOOP_PLACE_PATH}/check`]: { ...PASSED, ok: false, steps } });
    fireEvent.click(await screen.findByRole("button", { name: "Move calls here" }));
    const drawer = await screen.findByRole("dialog");
    expect(await within(drawer).findByText(/It holds another secret/)).toBeTruthy();
    fireEvent.change(within(drawer).getByLabelText(/Why/), { target: { value: "going live" } });
    expect(within(drawer).getByRole("button", { name: "Move calls" })).toHaveProperty("disabled", true);
    expect(within(drawer).getByRole("button", { name: "Check again" })).toBeTruthy();
  });

  it("lets an older version be passed over, in so many words", async () => {
    const steps = PASSED.steps.map((step) =>
      step.step === "version" ? { ...step, ok: false, said: "An older version than this release." } : step,
    );
    const { calls } = open(LOOP_PLACES, {
      [`POST ${LOOP_PLACE_PATH}/check`]: { ...PASSED, ok: false, only_version: true, steps },
      [`POST ${LOOP_PLACE_PATH}`]: problem(422, { title: "x", detail: "Put that right." }),
    });
    fireEvent.click(await screen.findByRole("button", { name: "Move calls here" }));
    const drawer = await screen.findByRole("dialog");
    fireEvent.change(within(drawer).getByLabelText(/Why/), { target: { value: "server down" } });
    fireEvent.click(await within(drawer).findByRole("button", { name: "Move anyway" }));
    // A refusal stays in the drawer, with what was typed.
    expect(await within(drawer).findByText(/Put that right/)).toBeTruthy();
    const sent = calls.find((call) => call.method === "POST" && call.path === LOOP_PLACE_PATH);
    expect(JSON.parse(sent?.body ?? "null").despite_version).toBe(true);
  });

  it("says when Pipecat Cloud stands in, and that it stands by before that", async () => {
    const ours: LoopPlaces = {
      ...LOOP_PLACES,
      runs_on: "own_server",
      next_call: "own_server",
      stand_in_ready: true,
      places: LOOP_PLACES.places.map((place) => ({ ...place, in_use: !place.in_use })),
    };
    const first = open(ours);
    expect(await screen.findByText("Stands by")).toBeTruthy();
    expect(screen.queryByText(/takes no calls, so/)).toBeNull();
    first.unmount();
    open({ ...ours, next_call: "pipecat_cloud" });
    expect(await screen.findByText("Our server takes no calls, so Pipecat Cloud does")).toBeTruthy();
    expect(within(row("Our own server")).getByText("Takes no calls")).toBeTruthy();
  });

  it("compares what hosting a minute costs, and asks for the figures it has not", async () => {
    const first = open(LOOP_PLACES);
    const table = await screen.findByRole("table", { name: "What hosting a minute costs" });
    expect(within(table).getByRole("row", { name: /1,000/ }).textContent).toContain("₹2.83");
    expect(screen.getByText(/cheaper from 820 minutes a month/)).toBeTruthy();
    expect(screen.getByText(/Clear and Studio rates still hold/)).toBeTruthy();
    first.unmount();
    open({
      ...LOOP_PLACES,
      places: LOOP_PLACES.places.map((place) =>
        place.in_use ? place : { ...place, address: null, set_up: false },
      ),
      hosting: {
        ...LOOP_PLACES.hosting,
        server_inr_month: null,
        breakeven_minutes: null,
        prices_with_hosting: ["Studio"],
        at: LOOP_PLACES.hosting.at.map((one) => ({ ...one, server_inr_per_min: null })),
      },
      server: null,
    });
    expect(await screen.findByText(/Not recorded yet: our server's monthly rent\./)).toBeTruthy();
    expect(screen.getByText(/Studio rate still holds/)).toBeTruthy();
    expect(within(row("Our own server")).queryByRole("button")).toBeNull();
  });

  it("checks one place on its own and keeps the page when the read fails", async () => {
    const first = open(LOOP_PLACES, { [`POST ${LOOP_PLACE_PATH}/check`]: PASSED });
    fireEvent.click(await screen.findByRole("button", { name: "Check our own server" }));
    expect(await screen.findByText("0 of 20 calls in use.")).toBeTruthy();
    first.unmount();
    renderAdminPage(<LoopHome access={ALLOWED} />, {
      [LOOP_PLACE_PATH]: problem(500, { title: "x", detail: "It did not load." }),
    });
    expect(await screen.findByText(/It did not load/)).toBeTruthy();
  });
});
