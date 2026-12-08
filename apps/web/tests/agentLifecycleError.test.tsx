import { fireEvent, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { LifecycleError } from "@/app/c/[slug]/agents/AgentLifecycle";
import { ApiProblem } from "@/lib/api/client";

import { LEGAL_READY } from "./fixtures/sharedReads";
import { renderClientPage } from "./harness";

/**
 * A refused "Get it ready" / "Switch on" offers the way on.
 *
 * On a new account the first press is refused for unaccepted agreements. They are accepted in
 * place, because the Agreements screen is one the trial sidebar hides.
 */

function refusal(code: string, detail: string): ApiProblem {
  return new ApiProblem(409, {
    type: `https://calevate.tech/problems/${code}`,
    title: "We could not complete that",
    detail,
    kind: "conflict",
  });
}

describe("LifecycleError", () => {
  it("opens an unaccepted-agreements refusal's acceptance in place, with no link away", async () => {
    await renderClientPage(
      <LifecycleError
        error={refusal(
          "agreements_not_accepted",
          "This account has not accepted its agreements, so its agents cannot be published.",
        )}
      />,
      { "/v1/legal/readiness": { ...LEGAL_READY, documents: [] } },
      "sunrise-homes",
    );
    expect(screen.getByText(/has not accepted its agreements/)).toBeTruthy();
    expect(screen.queryByRole("link")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Read and accept" }));
    expect(await screen.findByRole("dialog", { name: "Accept the agreements first" })).toBeTruthy();
  });

  it("shows only the notice when the refusal has no screen to send the owner to", async () => {
    await renderClientPage(
      <LifecycleError error={refusal("engine_rejected", "The voice platform did not answer.")} />,
      {},
      "sunrise-homes",
    );
    expect(screen.getByText(/did not answer/)).toBeTruthy();
    expect(screen.queryByRole("link")).toBeNull();
  });
});
