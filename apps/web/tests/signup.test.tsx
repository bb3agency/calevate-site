import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeAll, describe, expect, it, vi } from "vitest";

import { SIGNUP_TERMS_PATH } from "@/lib/api/signup";
import { BUSINESS_TYPES_PATH } from "@/lib/businessTypes";

import { problem, stillLoading, stubApi, type ApiCall } from "./harness";
import { SIGNUP_TERMS_FIXTURE } from "./signupTermsFixture";

/**
 * Signup — the front door of the self-serve motion (D-34), with the flag ON.
 *
 * ## Why this file renders directly instead of using a harness helper
 *
 * `renderClientPage` wraps its subject in `ClientRealmProvider`, and this screen has no
 * realm: its caller is a Clerk-verified user with NO organization yet, which is the whole
 * point of `POST /v1/auth/signup` (lib/api/signup.ts). `renderAdminPage` is the closer
 * model — no provider — but signup mounts its OWN `Providers` (it is outside both app
 * shells and therefore outside their QueryClients), so wrapping it in a second
 * QueryClientProvider would test a composition the app does not have. `stubApi` is used
 * unchanged: the network is still the only seam, and `calls` is where hard rule 6 is
 * asserted.
 *
 * ## Why the flag is set in `vi.hoisted`
 *
 * `SIGNUP_OPEN` is a build-time constant read at module scope, so it is fixed by the time
 * the page is imported. `vi.hoisted` runs above the imports, which is the only place a
 * value read at import time can be set. The CLOSED half of the behaviour — the default,
 * and the state most deployments are in — lives in `signupClosed.test.tsx` for the same
 * reason: it needs the constant to have the other value, and `vi.resetModules()` would
 * hand the page a second copy of React.
 *
 * Every test here is negative. The screen's danger is not that it fails to create a
 * workspace; it is that it says it did.
 */

vi.hoisted(() => {
  process.env.NEXT_PUBLIC_SELF_SERVE_SIGNUP_ENABLED = "true";
});

const SIGNUP = "/v1/auth/signup";

/** The response shape `POST /v1/auth/signup` returns on 201. */
const CREATED = {
  tenant_id: "0192f0aa-1111-7000-8000-000000000001",
  name: "Sri Sai Dental Care",
  slug: "sri-sai-dental-care",
  role: "owner",
  plan_tier: "self_serve",
  next_steps: ["Top up your wallet before any outbound call can go out."],
};

let SignupPage: () => React.ReactElement;

beforeAll(async () => {
  ({ default: SignupPage } = await import("@/app/signup/page"));
});

function fill(): void {
  fireEvent.change(screen.getByLabelText("Business name"), {
    target: { value: "Sri Sai Dental Care" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Change" }));
  fireEvent.change(screen.getByLabelText("Your web address"), {
    target: { value: "sri-sai-dental" },
  });
  fireEvent.change(screen.getByLabelText("Billing email"), {
    target: { value: "owner@srisai.example" },
  });
  // A required choice with no default (founder, REDESIGN-2).
  fireEvent.change(screen.getByLabelText("Kind of business"), { target: { value: "clinic" } });
  tickBoth();
}

const agreementsTick = () => screen.getByRole("checkbox", { name: /^I accept the Terms of Service/ });
const pledgeTick = () => screen.getByRole("checkbox", { name: "I take this pledge for my business." });

function tickBoth(): void {
  fireEvent.click(agreementsTick());
  fireEvent.click(pledgeTick());
}

/**
 * Render and let the realm's restore settle before touching the form (D-177).
 *
 * The page mounts `ClientSessionProvider` and shows the workspace form only to a caller
 * with a live session — a stranger gets the panel explaining how accounts are obtained.
 * The restore is a `fetch`, so a synchronous `render` returns with neither branch decided
 * and `getByLabelText` finds nothing. `stubApi` answers the restore by default; this is
 * what waits for it.
 */
async function mount(): Promise<void> {
  await act(async () => {
    render(<SignupPage />);
  });
  // Two reads decide what renders: the session restore and whether signing up is open.
  await screen.findByRole("button", { name: "Set up my business" });
  // The kinds of business arrive from the server (`GET /v1/public/business-types`).
  await screen.findByRole("option", { name: "Clinic or health" });
  // So do the two ticks' texts (`GET /v1/public/signup-terms`).
  await screen.findByRole("checkbox", { name: "I take this pledge for my business." });
}

async function submit(routes: Record<string, unknown>): Promise<ApiCall[]> {
  const calls = stubApi(routes);
  await mount();
  fill();
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "Set up my business" }));
  });
  return calls;
}

/** Everything the screen is currently saying, as one string. */
function pageText(): string {
  return document.body.textContent ?? "";
}

describe("while the session is still being restored", () => {
  it("draws neither form, so a signed-in owner never sees the create-account form first", async () => {
    const calls = stubApi({ "GET /v1/auth/client/session": stillLoading() });
    await act(async () => {
      render(<SignupPage />);
    });
    // Let the open/closed read land, so the page is past its own first skeleton.
    await vi.waitFor(() =>
      expect(calls.some((c) => c.path.endsWith("/sign-in-options"))).toBe(true),
    );
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });
    expect(screen.queryByText("Signing up online is closed")).toBeNull();
    expect(screen.queryByLabelText("Work email")).toBeNull();
    expect(screen.queryByRole("button", { name: "Set up my business" })).toBeNull();
  });
});

describe("a refused signup", () => {
  it("renders the refusal and NOT a success state", async () => {
    await submit({
      [SIGNUP]: problem(503, {
        type: "https://calevate.tech/problems/internal",
        title: "Service unavailable",
        detail: "We could not set up your business just now.",
        retryable: true,
      }),
    });

    expect(
      await screen.findByText("We could not set up your business just now."),
    ).toBeTruthy();
    // The three shapes a success would take. None of them may appear on a refusal.
    expect(pageText()).not.toContain("Sri Sai Dental Care is set up");
    expect(screen.queryByRole("link", { name: /^Open / })).toBeNull();
    expect(pageText()).not.toContain("/c/sri-sai-dental-care");
    // The form is still there to correct and resubmit — a refusal is not a dead end.
    expect(
      screen.queryByRole("button", { name: "Set up my business" }),
    ).not.toBeNull();
  });

  it("shows the kill switch as a closed door, not as a fault, and offers no form", async () => {
    await submit({
      [SIGNUP]: problem(403, {
        type: "https://calevate.tech/problems/signup_disabled",
        title: "Signup disabled",
        detail: "Self-serve signup is not enabled on this deployment.",
        remediation: "Ask us to set your business up.",
      }),
    });

    expect(await screen.findByText("Signing up online is closed")).toBeTruthy();
    // The server's own remediation, not ours.
    expect(pageText()).toContain(
      "Ask us to set your business up.",
    );
    // A form whose every submission is refused is a trap, so it is gone rather than
    // disabled — and there is certainly no success.
    expect(
      screen.queryByRole("button", { name: "Set up my business" }),
    ).toBeNull();
    expect(pageText()).not.toContain("Sri Sai Dental Care is set up");
  });

  it("sends an unverified account to confirm its address, and keeps a way back", async () => {
    /**
     * `email_not_verified` is a STEP, not a fault, and it is the ORDINARY state of a
     * brand-new account: `POST /v1/auth/signup` now requires `users.email_verified_at`
     * (`tenancy/signup.py::assert_email_verified`), and D-185 deliberately leaves an
     * account redeemed from an invitation unverified, because possession of a forwarded
     * link is not proof of the mailbox.
     *
     * Rendered through `ProblemNotice` this would be a red "something went wrong" over a
     * form the person can resubmit forever. What it must be instead is a signpost to the
     * door that clears it — and a way back, because the fix happens in another tab.
     */
    await submit({
      [SIGNUP]: problem(422, {
        type: "https://calevate.tech/problems/email_not_verified",
        title: "Confirm your email address first",
        detail: "Your email address has not been confirmed yet.",
        remediation:
          "Open your account settings and enter the code we send you.",
      }),
    });

    expect(
      await screen.findByText("Confirm your email address first"),
    ).toBeTruthy();
    // The server's own instruction, not a second copy of the rule in this file.
    expect(pageText()).toContain(
      "Open your account settings and enter the code we send you.",
    );
    // The door, and the way back. Without the first this is a dead end; without the
    // second the person retypes five fields after verifying in another tab.
    const link = screen.getByRole("link", { name: /Confirm my address/ });
    expect(link.getAttribute("href")).toBe("/auth/account");
    expect(
      screen.queryByRole("button", { name: "I have done that" }),
    ).not.toBeNull();
    // And it is not dressed as either of the other two closures, which have different
    // lifetimes and different instructions.
    expect(pageText()).not.toContain("Signing up online is closed");
    expect(pageText()).not.toContain("Sri Sai Dental Care is set up");
  });

  it("offers a retry for load-shedding, because that closure clears by itself", async () => {
    await submit({
      [SIGNUP]: problem(503, {
        type: "https://calevate.tech/problems/signup_load_shed",
        title: "Not now",
        detail: "New accounts are paused.",
      }),
    });

    expect(await screen.findByText("Not right now")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Try again" })).not.toBeNull();
    // The kill switch's copy must NOT be what a transient closure says: it would send a
    // business to support over a five-minute window.
    expect(pageText()).not.toContain("Signing up online is closed");
  });
});

describe("field-level refusals", () => {
  it("puts the server's message on the field it is about, and announces it there", async () => {
    await submit({
      [SIGNUP]: problem(422, {
        type: "https://calevate.tech/problems/validation_error",
        title: "Invalid",
        detail: "Check your answers.",
        fields: [
          {
            field: "slug",
            rule: "slug_taken",
            message: "That name is already taken.",
          },
        ],
      }),
    });

    const input = (await screen.findByLabelText(
      "Your web address",
    )) as HTMLInputElement;
    expect(input.getAttribute("aria-invalid")).toBe("true");
    const describedBy = input.getAttribute("aria-describedby") ?? "";
    const described = describedBy
      .split(" ")
      .map((id) => document.getElementById(id)?.textContent ?? "")
      .join(" ");
    expect(described).toContain("That name is already taken.");

    // Said once. The summary points at the field rather than repeating it, so a client
    // reading the top of the page and a client tabbing the form get one message each.
    expect(pageText().split("That name is already taken.").length - 1).toBe(1);
    expect(pageText()).not.toContain("Sri Sai Dental Care is set up");
  });

  it("never drops a message about a field this form does not render", async () => {
    await submit({
      [SIGNUP]: problem(422, {
        type: "https://calevate.tech/problems/validation_error",
        title: "Invalid",
        detail: "Check your answers.",
        fields: [
          {
            field: "plan_tier",
            rule: "not_self_assignable",
            message: "That tier is not open to you.",
          },
        ],
      }),
    });

    // `plan_tier` is sent by this form but has no control on it, so there is nowhere to
    // put the message except the summary — and a refusal the user never sees is worse
    // than one shown twice.
    expect(
      await screen.findByText("That tier is not open to you."),
    ).toBeTruthy();
    expect(pageText()).not.toContain("Sri Sai Dental Care is set up");
  });
});

describe("what a prospect types", () => {
  it("travels in the POST body and never in a URL (hard rule 6)", async () => {
    const calls = await submit({ [SIGNUP]: CREATED });

    // Asserted BEFORE the count, so the failure a future "check whether this slug is
    // free" GET produces names the rule it broke rather than reading as an off-by-one.
    // Not "no query string on the signup path" — nothing typed may appear ANYWHERE in
    // the URL of ANY request the screen made. A business name in a URL lands in access
    // logs, proxy logs and the next request's Referer.
    for (const made of calls) {
      expect(
        made.url,
        "no request may carry typed input in its URL",
      ).not.toContain("?");
      expect(made.url.toLowerCase()).not.toContain("sri-sai-dental");
      expect(made.url).not.toContain("owner@srisai.example");
      expect(made.url).not.toContain("Sri%20Sai");
    }
    // FIVE calls: the session restore, the sign-up switch, the business types and the signup
    // terms on mount, then the signup.
    // Named rather than counted away, so a fourth call still fails this the way it should.
    expect(calls.map((c) => c.path).sort()).toEqual(
      [
        "/v1/auth/client/session",
        "/v1/auth/client/sign-in-options",
        BUSINESS_TYPES_PATH,
        SIGNUP_TERMS_PATH,
        SIGNUP,
      ].sort(),
    );
    const call = calls.find((c) => c.path === SIGNUP)!;
    expect(call.method).toBe("POST");
    expect(call.path).toBe(SIGNUP);
    const body = JSON.parse(call.body ?? "{}");
    expect(body.business_name).toBe("Sri Sai Dental Care");
    expect(body.billing_email).toBe("owner@srisai.example");
  });

  it("makes no request at all before the form is submitted", async () => {
    const calls = stubApi({});
    await mount();
    fill();
    // The session restore, the sign-up switch, the business types and the signup terms are
    // the calls a mount may make, and none is "what a prospect typed" — nothing this screen
    // collects has been sent.
    expect(calls.map((c) => c.path).sort()).toEqual(
      ["/v1/auth/client/session", "/v1/auth/client/sign-in-options", BUSINESS_TYPES_PATH, SIGNUP_TERMS_PATH].sort(),
    );
  });
});

describe("the success panel", () => {
  it("claims nothing the API did not send", async () => {
    await submit({ [SIGNUP]: { ...CREATED, next_steps: [] } });

    expect(
      await screen.findByText("Sri Sai Dental Care is set up"),
    ).toBeTruthy();
    // An empty `next_steps` is the server saying there is nothing outstanding it wants to
    // name here. The screen must not invent the compliance list it happens to know about
    // — the wallet gate and the KYC requirement are the server's sentence (SURFACES §2c),
    // and a second copy here is a second copy to keep in step.
    const text = pageText();
    expect(text).not.toContain("Top up");
    expect(text).not.toContain("KYC");
    expect(text).not.toContain("verified number");
    // The role and the slug are printed from the response, so a response that named a
    // different one would print that one.
    expect(text).toContain("/c/sri-sai-dental-care");
    expect(text).toContain("owner");
  });

  it("prints the server's next steps verbatim", async () => {
    await submit({ [SIGNUP]: CREATED });
    expect(
      await screen.findByText(
        "Top up your wallet before any outbound call can go out.",
      ),
    ).toBeTruthy();
  });
});

describe("the framing this screen has to carry itself", () => {
  it("scrolls on its own, because globals.css hides the document's overflow", async () => {
    stubApi({});
    let container!: HTMLElement;
    await act(async () => {
      ({ container } = render(<SignupPage />));
    });
    // `html, body { overflow: hidden }` is there for the `/c` and `/admin` shells, and
    // this route has neither. Without an overflow container of its own the submit button
    // is simply unreachable on a short viewport — a bug no type checker can see.
    expect(container.firstElementChild?.className).toContain("overflow-y-auto");
  });
});

describe("the web address (e2e audit OB-22)", () => {
  it("is derived from the name and asked for only when the owner wants to change it", async () => {
    stubApi({});
    await mount();
    fireEvent.change(screen.getByLabelText("Business name"), { target: { value: "Lakeview Properties" } });
    expect(screen.queryByLabelText("Your web address")).toBeNull();
    expect(pageText()).toContain("/c/lakeview-properties");
    expect(pageText()).not.toContain("Workspace URL");
    fireEvent.click(screen.getByRole("button", { name: "Change" }));
    expect(screen.getByLabelText("Your web address")).toBeTruthy();
  });

  it("is asked for at once when the name cannot become one", async () => {
    stubApi({});
    await mount();
    fireEvent.change(screen.getByLabelText("Business name"), { target: { value: "★ ★ ★" } });
    expect(screen.getByLabelText("Your web address")).toBeTruthy();
  });
});

describe("the kind of business", () => {
  it("has no default and is refused in our words until one is chosen", async () => {
    const calls = stubApi({});
    await mount();
    const kind = screen.getByLabelText("Kind of business") as HTMLSelectElement;
    expect(kind.value).toBe("");
    fireEvent.change(screen.getByLabelText("Business name"), { target: { value: "Lakeview Properties" } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Set up my business" }));
    });
    expect(await screen.findByText("Choose the kind of business you run.")).toBeTruthy();
    expect(calls.some((c) => c.method === "POST" && c.path.includes("signup"))).toBe(false);
  });
});

describe("a web address someone else holds (W1.8)", () => {
  const AVAILABILITY = "POST /v1/auth/signup/slug-availability";
  const takenUnless = (free: string) => (call: ApiCall) => {
    const { slug } = JSON.parse(call.body ?? "{}") as { slug: string };
    return slug === free
      ? { slug, available: true, reason: null, message: null, suggestion: null }
      : { slug, available: false, reason: "taken", message: "Taken. Choose another web address.", suggestion: free };
  };

  it("fills in a free one in place of the one we would make, and says so", async () => {
    const calls = stubApi({ [AVAILABILITY]: takenUnless("rytu-khata-2") });
    await mount();
    fireEvent.change(screen.getByLabelText("Business name"), { target: { value: "Rytu Khata" } });
    expect(await screen.findByText("/c/rytu-khata is taken, so yours is this one.", {}, { timeout: 3000 })).toBeTruthy();
    expect(pageText()).toContain("/c/rytu-khata-2");
    expect(await screen.findByText("Free", {}, { timeout: 3000 })).toBeTruthy();
    // Asked in the body, never the URL (hard rule 6).
    for (const made of calls) expect(made.url).not.toContain("rytu");
  });

  it("offers the free one for an address typed, and sends nothing while it is taken", async () => {
    const calls = stubApi({ [AVAILABILITY]: takenUnless("sri-sai-dental-2"), [SIGNUP]: CREATED });
    await mount();
    fill();
    expect(await screen.findByText("Taken. Try sri-sai-dental-2.", {}, { timeout: 3000 })).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Set up my business" }));
    });
    expect(calls.some((c) => c.path === SIGNUP)).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Use sri-sai-dental-2" }));
    expect((screen.getByLabelText("Your web address") as HTMLInputElement).value).toBe("sri-sai-dental-2");
    expect(await screen.findByText("Free", {}, { timeout: 3000 })).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Set up my business" }));
    });
    const sent = calls.find((c) => c.path === SIGNUP);
    expect(JSON.parse(sent?.body ?? "{}").slug).toBe("sri-sai-dental-2");
  });

  it("says why a reserved address cannot be had", async () => {
    stubApi({
      [AVAILABILITY]: {
        slug: "dashboard",
        available: false,
        reason: "reserved",
        message: "Reserved. Choose another web address.",
        suggestion: null,
      },
    });
    await mount();
    fireEvent.change(screen.getByLabelText("Business name"), { target: { value: "Dashboard" } });
    expect(await screen.findByText("Reserved. Choose another web address.", {}, { timeout: 3000 })).toBeTruthy();
  });
});

describe("the agreements and the pledge (D-855: two ticks, asked once)", () => {
  it("are two separate ticks, neither ticked, with each document a link and the pledge in full", async () => {
    stubApi({});
    await mount();
    expect((agreementsTick() as HTMLInputElement).checked).toBe(false);
    expect((pledgeTick() as HTMLInputElement).checked).toBe(false);
    for (const doc of SIGNUP_TERMS_FIXTURE.documents) {
      const link = screen.getByRole("link", { name: new RegExp(`^${doc.title}`) });
      expect(link.getAttribute("href")).toBe(doc.href);
    }
    expect(pageText()).toContain("No cold calls. We call only people who already deal with us.");
  });

  it("sends nothing while either is unticked, and says which", async () => {
    for (const untick of [agreementsTick, pledgeTick]) {
      const calls = stubApi({ [SIGNUP]: CREATED });
      const { unmount } = await act(async () => render(<SignupPage />));
      await screen.findByRole("checkbox", { name: "I take this pledge for my business." });
      await screen.findByRole("option", { name: "Clinic or health" });
      fill();
      fireEvent.click(untick());
      await act(async () => {
        fireEvent.click(screen.getByRole("button", { name: "Set up my business" }));
      });
      expect(calls.some((c) => c.path === SIGNUP)).toBe(false);
      expect(
        screen.queryByText("Tick to accept the agreements.") ?? screen.queryByText("Tick to take the pledge."),
      ).not.toBeNull();
      unmount();
    }
  });

  it("carries every document's version, the wording's version and the pledge's, as served", async () => {
    const calls = await submit({ [SIGNUP]: CREATED });
    await screen.findByText("Sri Sai Dental Care is set up");
    const body = JSON.parse(calls.find((c) => c.path === SIGNUP)?.body ?? "{}");
    expect(body.agreements).toEqual({
      documents: SIGNUP_TERMS_FIXTURE.documents.map(({ slug, version }) => ({ slug, version })),
      statement_version: SIGNUP_TERMS_FIXTURE.acceptance_statement_version,
    });
    expect(body.pledge).toEqual({
      version: SIGNUP_TERMS_FIXTURE.pledge_version,
      text_sha256: SIGNUP_TERMS_FIXTURE.pledge_text_sha256,
    });
  });

  it("reads the texts again and asks again when they changed while the form was open", async () => {
    const calls = await submit({
      [SIGNUP]: problem(422, {
        type: "https://calevate.tech/problems/legal_version_not_current",
        title: "Out of date",
        detail: "The version of this document on your screen is out of date.",
      }),
    });
    expect(await screen.findByText("The agreements have just changed")).toBeTruthy();
    await vi.waitFor(() =>
      expect(calls.filter((c) => c.path === SIGNUP_TERMS_PATH).length).toBeGreaterThan(1),
    );
    expect((agreementsTick() as HTMLInputElement).checked).toBe(false);
    expect((pledgeTick() as HTMLInputElement).checked).toBe(false);
    expect(pageText()).not.toContain("Sri Sai Dental Care is set up");
  });
});
