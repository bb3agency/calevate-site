import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ConfirmDialog } from "@/components/confirmDialog";
import { SaveBar } from "@/components/console/saveBar";
import { ApiProblem } from "@/lib/api/client";

const refusal = (retryable: boolean) =>
  new ApiProblem(retryable ? 503 : 422, {
    type: "https://calevate.tech/problems/example",
    title: "We cannot do that",
    status: retryable ? 503 : 422,
    detail: "Example.",
    kind: retryable ? "dependency" : "business_rule",
    retryable,
    instance: "/v1/example",
  });

/** Whether the button's face after a refusal says so; its accessible name stays the action's. */
const offers = (name: string) => screen.getByRole("button", { name }).textContent?.includes("Try again");

/** A press that cannot succeed is not offered again as "Try again". */
describe("the shared save bar and confirm dialog after a refusal", () => {
  it.each([
    [true],
    [false],
  ])("offers Try again only when the server says it could work (%s)", (retryable) => {
    const error = refusal(retryable);
    const bar = render(<SaveBar label="Save changes" status="error" error={error} onCancel={() => undefined} />);
    expect(offers("Save changes")).toBe(retryable);
    bar.unmount();
    render(
      <ConfirmDialog title="Sure?" confirmLabel="Do it" pendingLabel="Doing…" status="error" error={error} onCancel={() => undefined} onConfirm={() => undefined}>
        It happens.
      </ConfirmDialog>,
    );
    expect(offers("Do it")).toBe(retryable);
  });
});
