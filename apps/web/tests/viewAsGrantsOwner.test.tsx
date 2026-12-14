import { act, render, screen } from "@testing-library/react";
import { expect, it } from "vitest";

import { ViewAsGrantsOwner } from "@/components/admin/viewAsGrantsOwner";
import { adminAuthn } from "@/lib/authn/adminAuthn";
import { AdminSessionGate, AdminSessionProvider } from "@/lib/authn/adminSession";
import { IMPERSONATION_GRANT_PATH, viewAsSession } from "@/lib/api/admin";
import { apiRequest } from "@/lib/api/client";

import { stubApi } from "./harness";

/** A view-as grant is one operator's: the API refuses it to the next one in the same tab. */

const operator = (n: number) => ({
  realm: "admin",
  subject_id: `0192f0aa-0000-7000-8000-00000000000${n}`,
  mfa_complete: true,
  email_verified: true,
  idle_timeout_seconds: 1800,
  stay_signed_in: false,
});

/** The console opens in the tab for whoever holds the session now. */
async function openConsole() {
  adminAuthn.reset();
  const view = render(
    <AdminSessionProvider>
      <AdminSessionGate>
        <ViewAsGrantsOwner />
        <p>the console</p>
      </AdminSessionGate>
    </AdminSessionProvider>,
  );
  await act(async () => {});
  await screen.findByText("the console");
  return view;
}

it("lets go of the grants the last operator left in the tab, and keeps its own", async () => {
  let signedIn = 1;
  let minted = 0;
  // One stub for the whole tab: `stubApi` drops every grant when it is called.
  const calls = stubApi({
    "GET /v1/auth/admin/session": () => operator(signedIn),
    [`POST ${IMPERSONATION_GRANT_PATH}`]: () => ({
      grant: `grant-${++minted}-of-${signedIn}`,
      expires_at: new Date(Date.now() + 15 * 60_000).toISOString(),
    }),
    "/v1/agents": [],
  });
  const grantSent = async () => {
    await apiRequest(viewAsSession("sri-traders"), "/v1/agents");
    return calls.filter((call) => call.path === "/v1/agents").at(-1)?.headers["X-Impersonation-Grant"];
  };

  (await openConsole()).unmount();
  expect(await grantSent()).toBe("grant-1-of-1");

  (await openConsole()).unmount();
  expect(await grantSent()).toBe("grant-1-of-1");

  signedIn = 2;
  (await openConsole()).unmount();
  expect(await grantSent()).toBe("grant-2-of-2");
});
