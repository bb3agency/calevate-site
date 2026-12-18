import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import IntegrationsPage from "@/app/c/[slug]/integrations/page";
import { ToastProvider } from "@/components/arc/toast";
import type { Delivery, Endpoint } from "@/lib/api/integrations";

import { browserOffline, problem, renderClientPage } from "./harness";
import { WHATSAPP_OFF_ROUTES } from "./fixtures/whatsapp";

/**
 * "What did you send?" on the integrations screen (D-23).
 *
 * The delivery log answers "did it arrive?"; the retained body answers "and what was in
 * it?". The second question is the one that ends a dispute, and it is also unredacted
 * personal data, so four things about this control are worth a test:
 *
 * 1. **It is not offered to a reader who cannot use it.** `calls:read_raw` is owner-only
 *    and an impersonating operator does not hold it either (core/rbac.py). A button that
 *    can only 403 is worse than no button.
 * 2. **It is not offered where there is nothing to show.** A copy is kept only while the
 *    tenant's lead-retention policy allows, an erasure destroys it, and events naming no
 *    customer never had one — so `payload_stored: false` renders as a stated absence, not
 *    a link into a refusal.
 * 3. **It is fetched on the press and at no other moment.** The GET writes an audit row
 *    (integrations/routes.py), so an automatic refetch would forge audit entries naming a
 *    person who did not ask.
 * 4. **§52: loading is a skeleton and failure is a refusal.** "We no longer keep a copy"
 *    is a real answer that must be shown as one, never as an empty panel.
 */

const PERMISSIONS = [
  "agents:read",
  "calls:read",
  "leads:read",
  "leads:write",
  "org:read",
  "org:manage",
];

const OWNER = {
  user_id: "u1",
  realm: "client",
  role: "owner",
  permissions: [...PERMISSIONS, "calls:read_raw"],
  impersonating: false,
  organization: {
    id: "o1",
    name: "Sri Clinic",
    slug: "acme",
    status: "active",
  },
};

/** Same screen, a reader without the raw-data permission. */
const STAFF = { ...OWNER, role: "staff", permissions: PERMISSIONS };

const ENDPOINTS: Endpoint[] = [
  {
    id: "e1",
    kind: "webhook",
    url: "https://crm.example/hook",
    events: ["lead.created"],
    active: true,
    secret_fingerprint: "abc12345",
    include_recording_url: false,
    include_transcript: false,
    include_raw_transcript: false,
    include_raw_phone: false,
    auto_subscribe_new_events: false,
    managed_by_api_key: false,
    created_at: "2026-08-01T10:00:00Z",
  },
];

function delivery(over: Partial<Delivery> = {}): Delivery {
  return {
    id: "d1",
    event_type: "lead.created",
    status: "delivered",
    attempts: 1,
    first_at: "2026-08-13T10:00:00Z",
    last_at: "2026-08-13T10:00:00Z",
    payload_stored: true,
    next_attempt_at: null,
    resendable: false,
    is_test: false,
    ...over,
  };
}

const BODY = '{"id":"d1","data":{"name":"Priya","phone":"+91XXXXXX0001"}}';

const PAYLOAD = {
  delivery_id: "d1",
  event_type: "lead.created",
  body: BODY,
  truncated: false,
  original_bytes: BODY.length,
  stored_at: "2026-08-13T10:00:01Z",
};

const page = <IntegrationsPage />;

function routes(over: Record<string, unknown> = {}) {
  return {
    "/v1/me": OWNER,
    "/v1/integrations/credentials": [],
    ...WHATSAPP_OFF_ROUTES,
    "/v1/integrations/connections/status": {
      google_calendar: false,
      zoho_crm: false,
      hubspot: false,
      sheets_share_with: null,
    },
    "/v1/integrations/endpoints": ENDPOINTS,
    // The create forms are built from the server's own options read, so the screen asks
    // for it. `sheets_delivery_available` decides whether the Sheets form is offered at
    // all; this file is about the delivery log, and true keeps the screen at full size.
    "/v1/integrations/events": {
      events: [
        "lead.created",
        "lead.updated",
        "call.completed",
        "campaign.completed",
      ],
      sheets_delivery_available: true,
    },
    "/v1/integrations/deliveries": [delivery()],
    ...over,
  };
}

describe("the retained delivery body", () => {
  it("is fetched only when the owner asks, and shown byte for byte", async () => {
    const { calls } = await renderClientPage(page, {
      ...routes(),
      "/v1/integrations/deliveries/d1/payload": PAYLOAD,
    });

    const payloadPath = "/v1/integrations/deliveries/d1/payload";
    // NO payload request of any shape, not merely none for THIS delivery: a hook that
    // fetched eagerly with a null id would ask for `.../null/payload` and slip past an
    // assertion keyed on the real path, while still writing an audit row per render in
    // production.
    expect(calls.filter((c) => c.path.endsWith("/payload"))).toEqual([]);
    expect(screen.queryByText(BODY)).toBeNull();

    fireEvent.click(await screen.findByRole("button", { name: "View" }));

    expect(await screen.findByText(BODY)).toBeTruthy();
    expect(calls.filter((c) => c.path === payloadPath)).toHaveLength(1);
  });

  /**
   * Hard rule 5, on the SECOND press — the same claim `callDetail.test.tsx` makes about
   * the raw transcript, because this is the same kind of route and it was left behind
   * when that one was fixed.
   *
   * `GET /v1/integrations/deliveries/{id}/payload` writes an `audit_log` row in the same
   * transaction as the read (integrations/routes.py), because the body is unredacted
   * customer data. The trail therefore has to count OPENINGS: served from a cache, a
   * second look leaves no second row and the log understates what was seen.
   */
  it("asks again on a second open, so every look is audited", async () => {
    const { calls } = await renderClientPage(page, {
      ...routes(),
      "/v1/integrations/deliveries/d1/payload": PAYLOAD,
    });
    const payloadPath = "/v1/integrations/deliveries/d1/payload";

    fireEvent.click(await screen.findByRole("button", { name: "View" }));
    expect(await screen.findByText(BODY)).toBeTruthy();
    expect(calls.filter((c) => c.path === payloadPath)).toHaveLength(1);

    fireEvent.click(await screen.findByRole("button", { name: "Hide" }));
    await waitFor(() => expect(screen.queryByText(BODY)).toBeNull());

    fireEvent.click(await screen.findByRole("button", { name: "View" }));
    expect(await screen.findByText(BODY)).toBeTruthy();
    expect(calls.filter((c) => c.path === payloadPath)).toHaveLength(2);
  });

  it("does not replay the last body while the new read is still in flight", async () => {
    // The other half of asking again. A panel that reopens on the PREVIOUS payload prints
    // a customer's details on the strength of a request that has not answered — and on a
    // switch between rows it would print the wrong customer's, under the new row's
    // heading.
    const { container } = await renderClientPage(page, {
      ...routes(),
      "/v1/integrations/deliveries/d1/payload": PAYLOAD,
    });

    fireEvent.click(await screen.findByRole("button", { name: "View" }));
    expect(await screen.findByText(BODY)).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: "Hide" }));

    await waitFor(() => expect(container.textContent).not.toContain(BODY));
  });

  it("is not offered at all to a reader without calls:read_raw", async () => {
    await renderClientPage(page, { ...routes({ "/v1/me": STAFF }) });

    // The delivery itself is still there — "did it arrive?" is staff's question too.
    expect(await screen.findByText("Arrived", { ignore: "option" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "View" })).toBeNull();
  });

  it("states the absence rather than offering a link into a refusal", async () => {
    await renderClientPage(page, {
      ...routes({
        "/v1/integrations/deliveries": [delivery({ payload_stored: false })],
      }),
    });

    expect(
      await screen.findByTitle(/No copy kept/),
    ).toBeTruthy();
    expect(screen.queryByRole("button", { name: "View" })).toBeNull();
  });

  it("shows a refusal, not an empty panel, when the copy is gone", async () => {
    await renderClientPage(page, {
      ...routes(),
      // The refusal the API actually sends (integrations/routes.py). `ProblemNotice`
      // renders `detail`, which is the sentence written for the client.
      "/v1/integrations/deliveries/d1/payload": problem(404, {
        type: "https://whybvoice.com/problems/delivery_body_not_retained",
        title: "No copy of this delivery is kept",
        detail: "We no longer hold a copy of what was sent for this delivery.",
        status: 404,
        kind: "not_found",
        retryable: false,
      }),
    });

    fireEvent.click(await screen.findByRole("button", { name: "View" }));

    const refusal = await screen.findByRole("alert");
    expect(refusal.textContent).toContain(
      "We no longer hold a copy of what was sent",
    );
    // A refusal, not an empty panel and not a stale body.
    expect(screen.queryByText(BODY)).toBeNull();
  });

  it("says when the copy it is showing is only part of what was sent", async () => {
    await renderClientPage(page, {
      ...routes(),
      "/v1/integrations/deliveries/d1/payload": {
        ...PAYLOAD,
        truncated: true,
        original_bytes: 4_000_000,
      },
    });

    fireEvent.click(await screen.findByRole("button", { name: "View" }));

    // The number is the SERVER's, and the sentence says our copy stops — a partial body
    // shown as if it were whole is a forensic record that lies.
    expect(
      await screen.findByText(/Only the first part of this body is kept/),
    ).toBeTruthy();
    expect(screen.getByText(/40,00,000 bytes/)).toBeTruthy();
  });
});

/**
 * The last live entry on the §52 guard's EXEMPT list, closed.
 *
 * The offer was gated on `me.data?.permissions?.includes("calls:read_raw") ?? false`, and
 * `me.data` is undefined while `/v1/me` is in flight AND after it fails. So an owner whose
 * `/v1/me` 503'd lost the "Sent" column and the View buttons with no explanation — the
 * screen implying a refusal it never received, which is the same defect the Leads export
 * carried and closed the same way: `useWriteAccess`, which answers "We could not check
 * whether you can …" for exactly this case.
 */
describe("the payload offer when we could not check the permission", () => {
  it("says we could not check, rather than silently withdrawing the column", async () => {
    const { container } = await renderClientPage(page, {
      ...routes({
        "/v1/me": problem(503, {
          title: "Service unavailable",
          retryable: true,
        }),
      }),
    });

    // The delivery log itself is unaffected — that read succeeded.
    expect(await screen.findByText("Arrived", { ignore: "option" })).toBeTruthy();
    // The sentence is PRESENT. "No View button" is also true of a staff user, of an
    // empty log, and of a card that failed to render at all.
    expect(container.textContent).toContain(
      "We could not check whether you can open a delivered payload",
    );
    expect(screen.queryByRole("button", { name: "View" })).toBeNull();
  });

  it("stays quiet for a reader who genuinely lacks the permission", async () => {
    // The distinction the fix turns on. A KNOWN refusal needs no sentence here — the
    // column is deliberately absent, "a permanently empty column is a promise the screen
    // cannot keep" — and printing one for every staff reader is the noise that stops the
    // real refusal above from being read.
    const { container } = await renderClientPage(page, {
      ...routes({ "/v1/me": STAFF }),
    });

    expect(await screen.findByText("Arrived", { ignore: "option" })).toBeTruthy();
    expect(container.textContent).not.toContain("open a delivered payload");
    expect(screen.queryByRole("button", { name: "View" })).toBeNull();
  });

  it("says nothing at all to a reader who has it", async () => {
    // A restriction note that renders for everybody is noise, and noise is how a real
    // refusal stops being read.
    const { container } = await renderClientPage(page, { ...routes() });

    expect(await screen.findByRole("button", { name: "View" })).toBeTruthy();
    expect(container.textContent).not.toContain("open a delivered payload");
  });
});

/**
 * §52 on the endpoint list and the delivery log — the `?.length` collapse the guard
 * cannot see.
 *
 * `endpoints.data?.length ? … : <EmptyState/>` and the delivery log's twin read the empty
 * state off a query whose `data` is undefined not only while it loads but after a FAILED
 * read AND for a query TanStack never started — the paused state a dropped connection
 * produces (`fetchStatus: "paused"`: `isLoading === false`, `error === null`, `data ===
 * undefined`). So "No endpoints yet" and "Nothing sent yet" were stated off requests that
 * never left the browser, and the endpoints card rendered a blank box on an outright
 * failure. Both now refuse on either non-answer, the way the dashboard's latest-calls card
 * does. `browserOffline()` flips the library's own switch, so this is the branch a lost
 * connection actually produces.
 */
describe("the integration logs when the read did not answer (§52)", () => {
  it("refuses rather than claiming an empty log over a read the browser never made", async () => {
    browserOffline();
    const { container } = await renderClientPage(page, routes());

    // Neither empty state may be stated about a request that was never sent.
    expect(container.textContent).not.toContain("No destinations yet");
    expect(container.textContent).not.toContain("Nothing sent yet");
    // Both cards say they did not load instead.
    expect(
      screen.getAllByText(
        "Try again in a moment. If it keeps happening, contact us.",
      ).length,
    ).toBeGreaterThanOrEqual(2);
  });

  it("refuses the endpoints failure once, in the card, not twice", async () => {
    // The endpoints read failure is now owned by the card (folded with the paused case),
    // and the page-level copy was removed so a failure does not render TWO identical
    // refusals. The delivery log succeeds here (non-empty), so this isolates the endpoints
    // card.
    await renderClientPage(page, {
      ...routes({
        "/v1/integrations/credentials": [],
        ...WHATSAPP_OFF_ROUTES,
        "/v1/integrations/connections/status": {
          google_calendar: false,
          zoho_crm: false,
          hubspot: false,
          sheets_share_with: null,
        },
        "/v1/integrations/endpoints": problem(503, {
          title: "Service unavailable",
          detail: "Your endpoints could not be read.",
          retryable: true,
        }),
      }),
    });

    // Present — the failure is a refusal, never the empty state or a blank box…
    expect(
      await screen.findAllByText("Your endpoints could not be read."),
    ).toHaveLength(1);
    // …and stated once, not once per place that used to carry it.
    expect(screen.queryByText("No destinations yet")).toBeNull();
  });
});

describe("changing what a destination is sent", () => {
  it("says it saved once the drawer has closed", async () => {
    await renderClientPage(<ToastProvider>{page}</ToastProvider>, {
      ...routes(),
      "PATCH /v1/integrations/endpoints/e1": ENDPOINTS[0],
    });
    fireEvent.click(await screen.findByRole("button", { name: "Change what is sent to https://crm.example/hook" }));
    const drawer = await screen.findByRole("dialog", { name: "Change what is sent" });
    fireEvent.click(within(drawer).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Change what is sent" })).toBeNull());
    expect(await screen.findByText("Saved")).toBeTruthy();
  });
});

describe("why a delivery did not arrive", () => {
  it("is behind a Why? on the row, in the server's words", async () => {
    const why = "LeadSquared refused your keys. Reconnect it on the Integrations page.";
    await renderClientPage(page, {
      ...routes(),
      "/v1/integrations/deliveries": [
        delivery({ id: "d2", status: "failed", payload_stored: false, why }),
        delivery({ id: "d3" }),
      ],
    });
    const log = await screen.findByRole("region", { name: "Delivery log" });
    const toggles = within(log).getAllByText("Why?");
    expect(toggles).toHaveLength(1);
    fireEvent.click(toggles[0]!);
    expect(within(log).getByText(why)).toBeTruthy();
  });
});
