import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import DoNotCallPage from "@/app/c/[slug]/do-not-call/page";
import { ToastProvider } from "@/components/arc/toast";
import type { Me } from "@/lib/api/client";
import { DNC_LIST_LIMIT, type DncEntry } from "@/lib/api/dnc";
import { OUTBOUND_CONSENT_POLICY_PATH } from "@/lib/api/outboundConsent";

import { noContent, problem, renderClientPage } from "./harness";

/**
 * The suppression list — ranked second, because it is the only client screen whose
 * mistakes are made of personal data rather than of copy.
 *
 * Three separate obligations meet here and they fail in different directions:
 *
 * - **Hard rule 5**, on the verdicts. `removable` is the server's `is_removable()`
 *   answer and the screen renders it rather than re-deriving it. A row that grows a
 *   Remove button the endpoint refuses teaches a client that our compliance rules are a
 *   bug; a consumer opt-out shown as undoable is worse than that, it is an invitation.
 * - **Hard rule 6**, on the number itself. The list is masked, and checking a number is
 *   a POST for one reason: a GET writes the number into access logs, proxies, the
 *   referrer of the next page and browser history. That is a property of the REQUEST,
 *   not of the DOM, and the harness records every request the screen made — so it can
 *   be asserted directly instead of trusted.
 * - **The refusal, on every path that could otherwise print a compliance claim.** "Nobody
 *   is suppressed yet" under a failed list request reads as "nobody is suppressed", and
 *   "not on the do-not-call list" under a failed check reads as clearance to dial. Both
 *   are sentences about a request that never landed, and both have a test below.
 *
 * The number below is what the list renders since D-436 — the whole E.164 string, so a
 * client can check it against the caller complaining that we rang them again. One
 * constant serves both the payload and the box an operator types into, which is the
 * point: they are the same number and the screen no longer renders it two ways. What is
 * still asserted is that it never reaches a URL (hard rule 6): the check is a POST body
 * and the delete carries an id.
 */

const PHONE = "+919876543210";
/** How the list and the dialog show it (`formatPhone`): grouped for reading, still in full. */
const SHOWN = "+91 98765 43210";
/** The national-format digits, which is the form a URL would carry. */
const PHONE_DIGITS = "9876543210";

const ME: Me = {
  impersonating: false,
  withheld_acts: [],
  permissions: ["leads:read", "leads:dispatch"],
  realm: "client",
  role: "owner",
  user_id: "user_1",
  organization: null,
};

/** A viewer who may read and check the list but not change it (`staff`). */
const READ_ONLY_ME: Me = { ...ME, permissions: ["leads:read"], role: "staff" };

const LIST_PATH = `/v1/dnc?limit=${DNC_LIST_LIMIT}`;
const COMPLAINTS_PATH = "/v1/call-complaints";

/**
 * The consent-posture card's read, answered in every table on this screen. Unanswered, the
 * card raised its own `role="alert"` on every render, and each `findByRole("alert")` below
 * resolved on THAT one — asserting a refusal that was not the one under test.
 */
const POLICY = {
  [OUTBOUND_CONSENT_POLICY_PATH]: { outbound_requires_consent: false },
  [COMPLAINTS_PATH]: [],
};

function entry(over: Partial<DncEntry> = {}): DncEntry {
  return {
    id: "0192f0aa-4444-7000-8000-000000000001",
    phone_e164: PHONE,
    added_at: "2026-07-01T10:00:00Z",
    removable: true,
    restorable: false,
    scope: "tenant",
    source: "manual",
    ...over,
  };
}

/**
 * Every Remove button on screen, by its ACCESSIBLE name rather than its label.
 *
 * The buttons are named for the row they act on ("Remove +919876543210 from the
 * do-not-call list") because forty identically-named buttons are forty identical
 * announcements to a screen reader. A literal `{ name: "Remove" }` would therefore match none of them and
 * every `queryByRole(...).toBeNull()` in this file would pass without testing anything.
 */
function removeButtons(): HTMLElement[] {
  return screen.queryAllByRole("button", { name: /^Remove / });
}

/**
 * Answer the un-suppress confirmation, having first checked that the row's own press
 * sent NOTHING.
 *
 * The order is the assertion. A helper that only clicked through would pass just as well
 * against a screen that fired the DELETE on the first press and put a dialog up
 * afterwards, which is the defect this dialog exists to fix.
 */
async function confirmUnsuppress(calls: { method: string }[]): Promise<void> {
  const dialog = await screen.findByRole("dialog");
  expect(
    calls.filter((call) => call.method === "DELETE"),
    "the row's Remove button must open the dialog and send nothing",
  ).toEqual([]);
  fireEvent.click(
    within(dialog).getByRole("button", { name: "Let agents call it" }),
  );
}

async function renderList(entries: DncEntry[], me: Me = ME) {
  return await renderClientPage(<DoNotCallPage />, {
    ...POLICY,
    "/v1/me": me,
    [LIST_PATH]: entries,
  });
}

describe("what the list says may be undone", () => {
  it("offers Remove only where the server said removable", async () => {
    const { container } = await renderList([entry({ source: "manual" })]);

    await screen.findByText(SHOWN);
    expect(removeButtons()).toHaveLength(1);
    expect(container.textContent).toContain("Added by your team");
  });

  it("renders a consumer opt-out as permanent, with no button anywhere near it", async () => {
    // The person themselves asked us to stop. The API refuses the delete
    // (`dnc_consumer_optout`); a button here would 400 and read as our bug rather than
    // as their decision.
    const { container } = await renderList([
      entry({ removable: false, source: "call_optout", scope: "tenant" }),
    ]);

    await screen.findByText(SHOWN);
    expect(removeButtons()).toHaveLength(0);
    expect(container.textContent).toContain("opt-out — cannot be undone");
    // The reason takes the button's place — a row with neither is a dead end.
    expect(container.textContent).toContain("Opted out on a call");
  });

  it("shows a platform-wide entry, marks it as OURS, and does not offer to remove it", async () => {
    // Shown deliberately: a number you cannot un-suppress is still a number you should
    // know is suppressed. Hiding it leaves a client wondering why someone is never
    // dialled and unable to find them anywhere.
    //
    // AND IT MAY NOT BE CALLED "the national list". A `global` row is a WHYB Voice
    // platform-wide suppression; `apps/api/compliance/dnc.py` says in terms that it is
    // "deliberately NOT the national DND register", and the national scrub is a wholly
    // separate mechanism (`compliance/preference_scrub.py`). This screen is what a client
    // quotes back to us when a caller complains, so the assertion is inverted as well as
    // replaced: the false claim must be ABSENT, not merely un-asserted.
    const { container } = await renderList([
      entry({ removable: false, scope: "global", source: "regulator" }),
    ]);

    await screen.findByText(SHOWN);
    expect(container.textContent).toContain("blocked by WHYB Voice for every account");
    expect(container.textContent).not.toContain("national list");
    expect(container.textContent).toContain("only WHYB Voice can remove it");
    expect(container.textContent).not.toContain("opt-out — cannot be undone");
    expect(removeButtons()).toHaveLength(0);
  });

  it("withholds Remove when the SERVER says not removable, whatever our own rule would say", async () => {
    // THE POINT OF `removable`. This row is `manual` + `tenant`, which is exactly the
    // pair `is_removable()` currently answers true for — so a screen that re-derived the
    // rule instead of rendering the flag would put a button here, and every such button
    // is a 400 the client reads as our bug. The flag is the only input.
    const { container } = await renderList([
      entry({ removable: false, source: "manual", scope: "tenant" }),
    ]);

    await screen.findByText(SHOWN);
    expect(removeButtons()).toHaveLength(0);
    expect(container.textContent).toContain("cannot be undone");
  });

  it("offers Remove when the SERVER says removable, for a source our own rule would refuse", async () => {
    // The same assertion from the other side, and the one that catches a "helpful"
    // client-side filter on `source`: if the server ever widens `REMOVABLE_SOURCES`, the
    // screen must follow it that day and not at the next frontend release.
    await renderList([
      entry({ removable: true, source: "call_optout", scope: "tenant" }),
    ]);

    await screen.findByText(SHOWN);
    expect(removeButtons()).toHaveLength(1);
  });

  it("keeps the row for a reason this build cannot name, rather than blanking it", async () => {
    // `DncEntryOut.source` is `string | null`. Fail VISIBLE: the row is a suppression
    // whatever we call it, and a suppression the client cannot see is one they will
    // ask us to explain.
    const { container } = await renderList([
      entry({ source: "a_source_added_later" }),
    ]);

    await screen.findByText(SHOWN);
    expect(container.textContent).toContain("A source added later");
    expect(removeButtons()).toHaveLength(1);
  });

  it("withholds Remove from a viewer who lacks the permission, on a removable row", async () => {
    // `removable` and "may YOU remove it" are two different questions and the row asks
    // both. Rendering the button for a `staff` viewer would be rendering a 403.
    const { container } = await renderList([entry()], READ_ONLY_ME);

    await screen.findByText(SHOWN);
    expect(removeButtons()).toHaveLength(0);
    expect(container.textContent).toContain(
      "Only an account owner can add or remove numbers",
    );
    // …and the row must not acquire the permanence copy it has not earned: this entry
    // IS removable, by someone else.
    expect(container.textContent).not.toContain("cannot be undone");
    // The write form goes with the permission, rather than waiting to answer 403.
    // One field checks and adds; what goes with the permission is the Add action.
    fireEvent.change(screen.getByLabelText("Phone numbers"), { target: { value: PHONE } });
    expect(screen.queryByRole("button", { name: /^Add / })).toBeNull();
  });

  it("deletes by entry id, and never sends the number anywhere", async () => {
    const { calls } = await renderClientPage(<DoNotCallPage />, {
      ...POLICY,
      "/v1/me": ME,
      [LIST_PATH]: [entry()],
      "DELETE /v1/dnc/0192f0aa-4444-7000-8000-000000000001": noContent(),
    });

    await screen.findByText(SHOWN);
    fireEvent.click(removeButtons()[0]);
    // Un-suppressing is confirmed now (🔒 DNC-1): the press opens the dialog and the
    // DELETE is the SECOND press. `confirmUnsuppress` asserts the first press sent
    // nothing, so this test still fails if the confirmation is ever removed.
    await confirmUnsuppress(calls);

    const deletes = () => calls.filter((call) => call.method === "DELETE");
    await waitFor(() => expect(deletes()).toHaveLength(1));
    expect(deletes()[0].path).toBe(
      "/v1/dnc/0192f0aa-4444-7000-8000-000000000001",
    );
    // The number does not travel at all: the row is addressed by its own id, so the
    // one string a URL must never carry (hard rule 6) is absent from it.
    expect(deletes()[0].url).not.toContain(PHONE_DIGITS);
  });
});

describe("restoring a person's opt-out", () => {
  const OPT_OUT_ID = "0192f0aa-4444-7000-8000-0000000000aa";
  const CALL_ID = "0192f0aa-5555-7000-8000-000000000001";
  const RECORD_ID = "0192f0aa-6666-7000-8000-000000000001";
  const EVIDENCE_PATH = `/v1/dnc/${OPT_OUT_ID}/evidence`;
  const RESTORE_KEY = `POST /v1/dnc/${OPT_OUT_ID}/restore`;
  const optOut = () =>
    entry({ id: OPT_OUT_ID, removable: false, restorable: true, source: "call_optout" });
  const evidence = {
    restorable: true,
    records: [
      {
        id: RECORD_ID,
        recorded_at: "2026-10-11T14:41:09Z",
        call_id: CALL_ID,
        detected_by: "engine_platform",
        matched_redacted: null,
      },
    ],
  };

  async function openRestore(calls: { method: string }[]) {
    await screen.findByText(SHOWN);
    expect(removeButtons()).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: /^Restore / }));
    const dialog = await screen.findByRole("dialog");
    await within(dialog).findByText(/The agent recorded it on the call/);
    expect(calls.filter((call) => call.method === "POST")).toEqual([]);
    return dialog;
  }

  it("shows what was recorded and on which call before anything is restored", async () => {
    const { calls } = await renderClientPage(<DoNotCallPage />, {
      ...POLICY,
      "/v1/me": ME,
      [LIST_PATH]: [optOut()],
      [EVIDENCE_PATH]: evidence,
      [RESTORE_KEY]: noContent(),
    });
    const dialog = await openRestore(calls);

    const link = within(dialog).getByRole("link", { name: "Open the call" });
    expect(link.getAttribute("href")).toContain(`/calls/${CALL_ID}`);
    expect(dialog.textContent).toContain("breaks the law");
    // Nothing is attested until a reason is chosen.
    const confirm = within(dialog).getByRole("button", { name: "Restore this number" });
    expect((confirm as HTMLButtonElement).disabled).toBe(true);

    fireEvent.click(within(dialog).getByLabelText(/They never asked to stop/));
    expect((confirm as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(confirm);

    const posts = () => calls.filter((call) => call.method === "POST");
    await waitFor(() => expect(posts()).toHaveLength(1));
    const [sent] = posts() as unknown as { url: string; body: string }[];
    expect(sent.url).not.toContain(PHONE_DIGITS);
    expect(JSON.parse(sent.body)).toEqual({
      ground: "never_asked",
      note: null,
      latest_evidence_id: RECORD_ID,
    });
  });

  it("says the number was restored once the dialog has closed", async () => {
    const { calls } = await renderClientPage(<ToastProvider><DoNotCallPage /></ToastProvider>, {
      ...POLICY,
      "/v1/me": ME,
      [LIST_PATH]: [optOut()],
      [EVIDENCE_PATH]: evidence,
      [RESTORE_KEY]: noContent(),
    });
    const dialog = await openRestore(calls);
    fireEvent.click(within(dialog).getByLabelText(/They never asked to stop/));
    fireEvent.click(within(dialog).getByRole("button", { name: "Restore this number" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(await screen.findByText("Number restored")).toBeTruthy();
  });

  it("shows the caller's own words when the agent that recorded it kept them", async () => {
    const { calls } = await renderClientPage(<DoNotCallPage />, {
      ...POLICY,
      "/v1/me": ME,
      [LIST_PATH]: [optOut()],
      [EVIDENCE_PATH]: {
        ...evidence,
        records: [{ ...evidence.records[0], matched_redacted: "please don't call me again" }],
      },
    });
    const dialog = await openRestore(calls);
    expect(within(dialog).getByText("please don't call me again")).toBeTruthy();
    expect(dialog.textContent).not.toContain("No words were kept");
  });

  it("asks how and when for a person who has since asked to be called", async () => {
    const { calls } = await renderClientPage(<DoNotCallPage />, {
      ...POLICY,
      "/v1/me": ME,
      [LIST_PATH]: [optOut()],
      [EVIDENCE_PATH]: evidence,
      [RESTORE_KEY]: noContent(),
    });
    const dialog = await openRestore(calls);
    const confirm = within(dialog).getByRole("button", {
      name: "Restore this number",
    }) as HTMLButtonElement;

    fireEvent.click(within(dialog).getByLabelText(/They have since asked to be called/));
    expect(confirm.disabled).toBe(true);
    fireEvent.change(within(dialog).getByLabelText("How and when did they ask?"), {
      target: { value: "Rang the office on 3 Oct" },
    });
    expect(confirm.disabled).toBe(false);
    fireEvent.click(confirm);

    await waitFor(() => expect(calls.filter((call) => call.method === "POST")).toHaveLength(1));
    const [sent] = calls.filter((call) => call.method === "POST") as unknown as { body: string }[];
    expect(JSON.parse(sent.body)).toMatchObject({
      ground: "asked_to_be_called",
      note: "Rang the office on 3 Oct",
    });
  });

  it("keeps the refusal inside the dialog when a newer opt-out landed meanwhile", async () => {
    const { calls } = await renderClientPage(<DoNotCallPage />, {
      ...POLICY,
      "/v1/me": ME,
      [LIST_PATH]: [optOut()],
      [EVIDENCE_PATH]: evidence,
      [RESTORE_KEY]: problem(409, {
        type: "https://whybvoice.com/problems/dnc_restore_stale",
        title: "We could not complete that",
        detail: "A newer opt-out was recorded for this number since you opened it.",
      }),
    });
    const dialog = await openRestore(calls);
    fireEvent.click(within(dialog).getByLabelText(/They never asked to stop/));
    fireEvent.click(within(dialog).getByRole("button", { name: "Restore this number" }));

    await within(dialog).findByText(/A newer opt-out was recorded/);
    expect(screen.getByRole("dialog")).toBeTruthy();
  });

  it("tells a viewer without the authority who can restore it, with no button", async () => {
    const { container } = await renderList([optOut()], READ_ONLY_ME);
    await screen.findByText(SHOWN);
    expect(screen.queryByRole("button", { name: /^Restore / })).toBeNull();
    expect(container.textContent).toContain("an owner can restore it");
  });
});

describe("when the list itself does not load", () => {
  it("refuses, and does NOT report that nobody is suppressed", async () => {
    // The worst sentence this screen can print. "Nobody is suppressed yet" under a
    // request that never landed is not an empty state, it is a compliance claim made on
    // no evidence — and the client acts on it by launching a campaign.
    const { container } = await renderClientPage(<DoNotCallPage />, {
    ...POLICY,
      "/v1/me": ME,
      [LIST_PATH]: problem(503, {
        title: "Service unavailable",
        detail: "We could not read your suppression list.",
      }),
    });

    // The refusal BY ITS OWN TEXT, not "an alert exists". A late-resolving alert from an
    // earlier test in this file can still be mounted when this one renders, and
    // `findByRole` throws on two matches — so the assertion was failing on the harness
    // rather than on the page.
    await screen.findByText(/could not read your suppression list/i);
    expect(container.textContent).not.toContain("No numbers on your list yet");
    // …and no rows either: a failed list renders no number at all.
    expect(container.textContent).not.toContain(PHONE);
  });

  it("offers Try again when who-this-account-may-call did not load, and shows the switch once it does", async () => {
    let reads = 0;
    await renderClientPage(<DoNotCallPage />, {
      "/v1/me": ME,
      [LIST_PATH]: [],
      [COMPLAINTS_PATH]: [],
      [OUTBOUND_CONSENT_POLICY_PATH]: () => {
        reads += 1;
        return reads === 1
          ? problem(503, { title: "Service unavailable", kind: "transient", retryable: true })
          : { outbound_requires_consent: false };
      },
    });
    const region = await screen.findByRole("region", { name: "Who this account may call" });
    fireEvent.click(await within(region).findByRole("button", { name: "Try again" }));
    expect(await within(region).findByRole("switch")).toBeTruthy();
  });

  it("says so when it cannot even find out whether you may write", async () => {
    // `/v1/me` failing used to delete the Add card in silence — "we could not ask" and
    // "you may not" rendered identically, as empty space, and the client's only clue was
    // a form that had been there yesterday.
    const { container } = await renderClientPage(<DoNotCallPage />, {
    ...POLICY,
      "/v1/me": problem(503, { title: "Service unavailable" }),
      [LIST_PATH]: [],
    });

    await screen.findByText(
      /We could not check whether you can add or remove numbers/,
    );
    // One field checks and adds; what goes with the permission is the Add action.
    fireEvent.change(screen.getByLabelText("Phone numbers"), { target: { value: PHONE } });
    expect(screen.queryByRole("button", { name: /^Add / })).toBeNull();
    expect(container.textContent).not.toContain("Only an account owner");
  });

  it("does not print the row count as a total when the response is at the endpoint's ceiling", async () => {
    // `/v1/dnc` clamps to `MAX_LIST` and has no offset, so a full-length response is a
    // TRUNCATION. Calling its length "500 entries" would be the Leads table's old stage
    // tally all over again: a number about our query, read as a number about the client.
    const rows = Array.from({ length: DNC_LIST_LIMIT }, (_, i) =>
      entry({
        id: `0192f0aa-4444-7000-8000-${String(i).padStart(12, "0")}`,
        phone_e164: `+9198765400${String(i % 100).padStart(2, "0")}`,
      }),
    );
    const { container } = await renderClientPage(<DoNotCallPage />, {
    ...POLICY,
      "/v1/me": ME,
      [LIST_PATH]: rows,
    });

    await screen.findByText("Showing the 500 most recently added", {
      exact: false,
    });
    expect(container.textContent).not.toContain("500 numbers");
    // A real full-length list, so the timeout is explicit and generous rather than left
    // at vitest's 5s default: this renders five hundred rows, and it shares a machine
    // with `wireLookupGuard`'s whole-program `tsc` build. It runs in under two seconds
    // idle and blew the default the first time the suite ran them together — and a guard
    // that fails on a busy machine is a guard somebody deletes.
  }, 30_000);

  it("renders no heading of its own — the shell already prints the page title", async () => {
    const { container } = await renderList([]);

    await screen.findByText("No numbers on your list yet");
    expect(container.querySelector("h1")).toBeNull();
  });
});

describe("adding numbers", () => {
  async function addTwo(answer: unknown) {
    const rendered = await renderClientPage(<DoNotCallPage />, {
    ...POLICY,
      "/v1/me": ME,
      [LIST_PATH]: [],
      "/v1/dnc": answer,
    });
    const box = (await screen.findByLabelText("Phone numbers")) as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: `${PHONE}\n9876543211` } });
    fireEvent.click(screen.getByRole("button", { name: /^Add 2 numbers/ }));
    return { ...rendered, box };
  }

  it("sends the numbers in the body and never in a URL", async () => {
    const { calls } = await addTwo({
      added: 2,
      already_suppressed: 0,
      malformed: 0,
    });

    await screen.findByText("Added");
    const posted = calls.filter(
      (c) => c.path === "/v1/dnc" && c.method === "POST",
    );
    expect(posted).toHaveLength(1);
    expect(posted[0].body).toContain("9876543211");
    for (const call of calls) {
      expect(
        call.url,
        `${call.method} ${call.path} carries a number in its URL`,
      ).not.toContain(PHONE_DIGITS);
    }
  });

  it("answers with counts only — never with which number went where", async () => {
    // `AddNumbersOut` is three integers BY DESIGN: who asked us to stop calling them is
    // itself personal data, so neither the response nor the audit row carries numbers.
    // A screen that echoed the pasted list back as a per-number result would reintroduce
    // exactly what the API refused to send.
    const { container, box } = await addTwo({
      added: 1,
      already_suppressed: 1,
      malformed: 0,
    });

    await screen.findByText("Added");
    expect(container.textContent).toContain("Already on the list");
    expect(container.textContent).toContain("Not a usable number");
    // Cleared on success, so the numbers do not sit on screen next to a result that
    // cannot speak about them individually.
    expect(box.value).toBe("");
    expect(container.textContent).not.toContain("9876543210");
    expect(container.textContent).not.toContain("9876543211");
  });

  it("clears the last add's counts once the next number is typed, so they never sit under it", async () => {
    const { container, box } = await addTwo({ added: 2, already_suppressed: 0, malformed: 0 });
    await waitFor(() => expect(container.textContent).toContain("Already on the list"));
    fireEvent.change(box, { target: { value: "9876543219" } });
    expect(container.textContent).not.toContain("Already on the list");
  });

  it("renders a refusal instead of counts when the add fails", async () => {
    const { container } = await addTwo(
      problem(422, {
        title: "Too many numbers",
        detail: "Add up to 2,000 at a time.",
      }),
    );

    expect((await screen.findByRole("alert")).textContent).toContain(
      "Add up to 2,000 at a time.",
    );
    // No tile may appear: "Added 0" beside a failed request reads as "we processed your
    // list and none of it counted", which is a different and much worse sentence.
    expect(container.textContent).not.toContain("Suppressed from now on");
  });
});

describe("checking a number", () => {
  async function check(answer: unknown, me: Me = ME) {
    const rendered = await renderClientPage(<DoNotCallPage />, {
    ...POLICY,
      "/v1/me": me,
      [LIST_PATH]: [],
      "/v1/dnc/check": answer,
    });
    fireEvent.change(await screen.findByLabelText("Phone numbers"), {
      target: { value: PHONE },
    });
    fireEvent.click(screen.getByRole("button", { name: "Check" }));
    return rendered;
  }

  it("never puts the number in a URL — it is the personal data", async () => {
    // Hard rule 6 asserted at the wire, not at the DOM. A `useQuery` here would put the
    // number in a cache key that outlives the answer, and a GET would put it in the
    // access log of every hop between the browser and us. The harness recorded every
    // request the screen made; none of them may carry it.
    const { calls } = await check({
      valid: true,
      suppressed: true,
      scope: "tenant",
    });

    await screen.findByText(/This number is suppressed/);
    const posted = calls.filter((c) => c.path === "/v1/dnc/check");
    expect(posted).toHaveLength(1);
    expect(posted[0].method).toBe("POST");
    expect(posted[0].body).toBe(JSON.stringify({ phone: PHONE }));

    for (const call of calls) {
      expect(
        call.url,
        `${call.method} ${call.path} carries the number in its URL`,
      ).not.toContain("9876543210");
    }
  });

  it("stays available to a viewer who may not write, because the read permission differs", async () => {
    // `/v1/dnc/check` is `leads:read`; only add/remove are `leads:dispatch`. Gating the
    // check on the write permission would take the answer away from `staff` and from a
    // read-only support session — the two principals most likely to be asking it.
    await check(
      { valid: true, suppressed: true, scope: "tenant" },
      READ_ONLY_ME,
    );
    await screen.findByText(/This number is suppressed/);
  });

  it("does not render a bad number as a clean bill of health", async () => {
    // The dangerous confusion on this card. `valid: false` means we could not parse it
    // at all — rendering the green "not on the do-not-call list" panel would tell a
    // client we checked a number we never looked at.
    const { container } = await check({
      valid: false,
      suppressed: false,
      scope: null,
    });

    await screen.findByText(/does not look like a phone number/);
    expect(container.textContent).not.toContain("not on the do-not-call list");
    expect(container.textContent).not.toContain("This number is suppressed");
  });

  it("renders a refusal, not a verdict, when the check itself fails", async () => {
    // Same shape as the list failure and a worse consequence: this card's green panel is
    // the one a client reads as permission to dial, so a request that never landed must
    // produce no panel at all.
    const { container } = await check(
      problem(503, { title: "Service unavailable" }),
    );

    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(container.textContent).not.toContain("not on the do-not-call list");
    expect(container.textContent).not.toContain("This number is suppressed");
    expect(container.textContent).not.toContain(
      "does not look like a phone number",
    );
  });

  it("says a clear number is clear WITHOUT saying it may be called", async () => {
    // The DNC list is one gate of several. "Not suppressed" is not "dial away" —
    // calling hours and consent are separate refusals, and a client who reads this
    // panel as clearance will report the next block as a fault.
    const { container } = await check({
      valid: true,
      suppressed: false,
      scope: null,
    });

    await screen.findByText(/not on the do-not-call list/);
    expect(container.textContent).toContain(
      "Other checks, such as calling hours and consent, still apply",
    );
  });

  it("names which list a suppressed number is on, because the two end differently", async () => {
    const { container } = await check({
      valid: true,
      suppressed: true,
      scope: "global",
    });

    await screen.findByText(/This number is suppressed/);
    // A national-list hit cannot be cleared from this account at all; a tenant-list hit
    // can. Flattening the two would send a client looking for a row they cannot remove.
    expect(container.textContent).toContain(
      "it cannot be removed from this account",
    );
    expect(container.textContent).not.toContain(
      "It was added to your account's list.",
    );
  });
});

/**
 * DNC-1 🔒 — putting a person back in the dial pool is a decision, not a click.
 *
 * "Remove" used to call the DELETE straight out of `onClick`. The consequence is that
 * agents will ring that person again, immediately: this screen's own header says the list
 * is checked live before every single call, which is as true of a removal as it is of an
 * addition. Under TCCCPR a wrongly-removed suppression is a call that should not have
 * happened, and the friction on this lane was inverted before this — `/data-rights` makes
 * a client type the word ERASE to destroy a person's data, while returning a person to the
 * dial pool cost one press.
 *
 * The tests are about the ORDER of effects, because that is the whole of the fix: nothing
 * may leave the browser until the second press.
 */
describe("un-suppressing is confirmed before it happens", () => {
  it("sends nothing on the first press, and names the number in the dialog", async () => {
    const { calls } = await renderList([entry()]);

    await screen.findByText(SHOWN);
    fireEvent.click(removeButtons()[0]);

    const dialog = await screen.findByRole("dialog");
    expect(calls.filter((call) => call.method === "DELETE")).toEqual([]);
    // Target, not merely intent: a confirmation that cannot say WHICH number confirms
    // that a removal was meant and says nothing about whose.
    expect(within(dialog).getByText(SHOWN)).toBeTruthy();
    // …and the consequence, in the client's terms rather than as a restatement of the
    // command (NN/g, *Preventing User Errors*).
    expect(dialog.textContent).toContain("able to ring this person again");
  });

  it("leaves the number suppressed when the client backs out", async () => {
    const { calls } = await renderList([entry()]);

    await screen.findByText(SHOWN);
    fireEvent.click(removeButtons()[0]);
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Keep it on the list" }),
    );

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(calls.filter((call) => call.method === "DELETE")).toEqual([]);
    // The row is still there, still offering the control — cancelling is not a state the
    // screen has to be reloaded out of.
    expect(removeButtons()).toHaveLength(1);
  });

  it("is a real modal: labelled, and focus is inside it", async () => {
    // `aria-modal` without a focus trap is the half of the contract that leaves a
    // keyboard user typing into the page behind the dialog. `useFocusTrap` is the shared
    // implementation and this is the assertion that this dialog actually uses it.
    await renderList([entry()]);

    await screen.findByText(SHOWN);
    fireEvent.click(removeButtons()[0]);

    const dialog = await screen.findByRole("dialog");
    expect(dialog.getAttribute("aria-modal")).toBe("true");
    expect(dialog.getAttribute("aria-labelledby")).toBeTruthy();
    expect(dialog.contains(document.activeElement)).toBe(true);
  });

  it("stays open, showing the server's refusal, when the delete fails", async () => {
    // A dialog that closed on a failure would say the number is no longer suppressed
    // when it still is — a compliance claim made about a request that was refused.
    const { calls } = await renderClientPage(<DoNotCallPage />, {
    ...POLICY,
      "/v1/me": ME,
      [LIST_PATH]: [entry()],
      "/v1/dnc/0192f0aa-4444-7000-8000-000000000001": problem(422, {
        title: "Request rejected by a business rule",
        detail:
          "This number recorded a consumer opt-out and cannot be removed.",
        kind: "business_rule",
      }),
    });

    await screen.findByText(SHOWN);
    fireEvent.click(removeButtons()[0]);
    await confirmUnsuppress(calls);

    const dialog = await screen.findByRole("dialog");
    await waitFor(() =>
      expect(dialog.textContent).toContain("recorded a consumer opt-out"),
    );
  });
});

/**
 * The sentences on this screen that ARE the compliance notice, pinned so a content pass
 * cannot take one away and leave the suite green.
 *
 * The assertions above test behaviour — a POST body, a dialog that sends nothing, a
 * `removable` verdict rendered rather than re-derived. None of them held the words. But
 * on a TCCCPR surface the words are the interface: "no agent will call it" is the promise
 * the client repeats to a complaining caller, "other checks still apply" is what stops a
 * green tick being read as clearance to dial, and the per-reason note is the only place
 * the form says which choices cannot be taken back.
 */
describe("do not call — the compliance notice printed on the screen", () => {
  it("says the list binds a running campaign, not just the next one", async () => {
    const { container } = await renderList([]);
    await screen.findByText(/No numbers on your list yet/);

    expect(container.textContent).toContain(
      "Checked live before every single call",
    );
    expect(container.textContent).toContain(
      "including for a campaign that is already running",
    );
  });

  it("never lets a clean check read as clearance to dial", async () => {
    const { container } = await renderClientPage(<DoNotCallPage />, {
    ...POLICY,
      "/v1/me": ME,
      [LIST_PATH]: [],
      "/v1/dnc/check": { valid: true, suppressed: false, scope: null },
    });
    fireEvent.change(await screen.findByLabelText("Phone numbers"), {
      target: { value: PHONE },
    });
    fireEvent.click(screen.getByRole("button", { name: "Check" }));

    await screen.findByText(/not on the do-not-call list/);
    // The qualification is the point of the sentence: this card answers ONE gate.
    expect(container.textContent).toContain("calling hours");
    expect(container.textContent).toContain("still apply to any actual call");
  });

  it("says outright that a suppressed number will not be dialled", async () => {
    const { container } = await renderClientPage(<DoNotCallPage />, {
    ...POLICY,
      "/v1/me": ME,
      [LIST_PATH]: [],
      "/v1/dnc/check": { valid: true, suppressed: true, scope: "tenant" },
    });
    fireEvent.change(await screen.findByLabelText("Phone numbers"), {
      target: { value: PHONE },
    });
    fireEvent.click(screen.getByRole("button", { name: "Check" }));

    await screen.findByText(/This number is suppressed/);
    expect(container.textContent).toContain("no agent will call it");
  });

  it("says which reasons stay on the list, before the reason is chosen", async () => {
    // Only a typed entry is removable, and the note is `aria-describedby` the select, so
    // it is read WITH the control rather than sitting beside it (WCAG 3.3.2).
    const { container } = await renderList([]);
    // The reason appears with the first number typed, before Add can be pressed.
    fireEvent.change(await screen.findByLabelText("Phone numbers"), { target: { value: PHONE } });
    const select = await screen.findByLabelText("Reason");

    expect(select.getAttribute("aria-describedby")).toBe("dnc-source-note");
    fireEvent.change(select, { target: { value: "customer_request" } });
    expect(container.textContent).toContain(
      "Stays on the list. If it was a mistake, restore it later and say why.",
    );
  });
});

describe("complaints about the business's calls", () => {
  const complaint = {
    id: "0192f0aa-5555-7000-8000-000000000001",
    status: "open",
    from_number: "+914049001234",
    to_number: "+919876543210",
    call_id: null,
    call_date: "2026-12-01",
    registered_at: "2026-12-10T08:00:00Z",
    proof_due_at: "2026-12-16T18:30:00Z",
    proof_sent_at: null,
  };

  it("shows each complaint with its due date and a button to send proof", async () => {
    await renderClientPage(<DoNotCallPage />, {
      ...POLICY,
      "/v1/me": ME,
      [LIST_PATH]: [],
      [COMPLAINTS_PATH]: [complaint, { ...complaint, id: "c2", status: "accepted", to_number: "+919000000001" }],
      "/v1/help/contact": { available: true, phone: "+919999900000", hours: "9 to 6" },
    });
    expect(await screen.findByText("Complaints about your calls")).toBeTruthy();
    expect(screen.getByText("Proof needed")).toBeTruthy();
    expect(screen.getByText("Closed")).toBeTruthy();
    // Grouped like the numbers on the list below it, never the raw E.164.
    expect(screen.getByText("+91 98765 43210")).toBeTruthy();
    expect(screen.getByText(/^By /)).toBeTruthy();
    const send = await screen.findByRole("link", { name: "Send proof" });
    expect(send.getAttribute("href")).toBe("https://wa.me/919999900000");
    expect(screen.getAllByRole("link", { name: "Send proof" })).toHaveLength(1);
  });

  it("offers proof by email when nobody answers WhatsApp", async () => {
    await renderClientPage(<DoNotCallPage />, {
      ...POLICY,
      "/v1/me": ME,
      [LIST_PATH]: [],
      [COMPLAINTS_PATH]: [complaint],
      "/v1/help/contact": { available: false, phone: null, hours: null },
    });
    const send = await screen.findByRole("link", { name: "Send proof" });
    const href = send.getAttribute("href") ?? "";
    expect(href.startsWith("mailto:")).toBe(true);
    expect(href).toContain("@");
    expect(decodeURIComponent(href)).toContain(complaint.id);
    expect(href).not.toContain(complaint.to_number.slice(3));
  });

  it("still offers proof by email when the contact read fails", async () => {
    await renderClientPage(<DoNotCallPage />, {
      ...POLICY,
      "/v1/me": ME,
      [LIST_PATH]: [],
      [COMPLAINTS_PATH]: [complaint],
      "/v1/help/contact": problem(503, { title: "Service unavailable" }),
    });
    const send = await screen.findByRole("link", { name: "Send proof" });
    expect(send.getAttribute("href")?.startsWith("mailto:")).toBe(true);
  });

  it("says nothing when there is no complaint", async () => {
    await renderList([]);
    expect(screen.queryByText("Complaints about your calls")).toBeNull();
  });

  it("says when the complaints did not load", async () => {
    await renderClientPage(<DoNotCallPage />, {
      ...POLICY,
      "/v1/me": ME,
      [LIST_PATH]: [],
      [COMPLAINTS_PATH]: problem(503, {
        title: "Service unavailable",
        detail: "We could not read your complaints.",
      }),
    });
    expect(await screen.findByText(/could not read your complaints/i)).toBeTruthy();
  });
});
