import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import ClientConsoleJunction from "@/app/c/page";
import { CLIENT_SIGN_IN_PATH } from "@/lib/authn/clientAuthn";

import { problem, renderClientPage } from "./harness";

/** E2E audit OB-34: the junction's failure said "there is no list of yours to choose from yet". */
describe("the console junction when it cannot open an account", () => {
  it("says what to do in one line and offers one button", async () => {
    await renderClientPage(<ClientConsoleJunction />, {
      "/v1/me": problem(500, { title: "Server error", detail: "Something went wrong." }),
    });
    expect(await screen.findByText("We could not open your console")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Sign in again" }).getAttribute("href")).toBe(CLIENT_SIGN_IN_PATH);
    expect(document.body.textContent).not.toContain("no list of yours");
  });
});

describe("the console junction for a person in more than one account", () => {
  it("lists the accounts to choose from, never the API's own words", async () => {
    await renderClientPage(<ClientConsoleJunction />, {
      "/v1/me": problem(400, {
        type: "https://calevate.tech/problems/org_required",
        title: "Account not specified",
        detail: "You belong to more than one account; name one.",
      }),
      "/v1/auth/client/accounts": {
        accounts: [
          { slug: "rytu-khata", name: "Rytu Khata", role: "owner" },
          { slug: "rytu-khata-trial", name: "Rytu Khata Trial", role: "owner" },
        ],
        more: false,
      },
    });
    expect(await screen.findByText("Choose an account")).toBeTruthy();
    const hrefs = screen.getAllByRole("link").map((link) => link.getAttribute("href"));
    expect(hrefs).toContain("/c/rytu-khata");
    expect(hrefs).toContain("/c/rytu-khata-trial");
    expect(screen.getByText("Rytu Khata Trial")).toBeTruthy();
    expect(document.body.textContent).not.toContain("X-Org-Slug");
  });
});
