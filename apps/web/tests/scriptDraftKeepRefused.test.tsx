/**
 * A Pip draft whose Keep is refused (founder, 27 Nov 2026: the owner read the button's "Try
 * again" as "ask Pip again" and kept pressing it). A refusal another press cannot cure never
 * wears "Try again".
 */

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ActionButton } from "@/components/arc/feedback";
import { ScriptDraftLive } from "@/components/scriptDraft/ScriptDraftLive";
import { API_BASE, type Session } from "@/lib/api/client";
import type { DraftChange } from "@/lib/scriptDraft/stream";


const SESSION: Session = { orgSlug: "acme" };

afterEach(() => {
  vi.unstubAllGlobals();
});

const CHANGES: DraftChange[] = [
  { path: "opening_line", label: "Opening line", op: "changed", before: "Hello.", after: "Namaste, Sunrise Homes here." },
];

function frame(event: string, data: unknown): string {
  return `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
}

const READY = [
  frame("phase", { phase: "writing", detail: null }),
  frame("phase", { phase: "ready", detail: null }),
  frame("diff", { changes: CHANGES, proposal_id: "p1" }),
];

const UNAVAILABLE = {
  type: "urn:calevate:dependency/engine_unavailable",
  title: "Calls are not answering",
  detail: "We could not reach the calling system.",
  kind: "dependency",
  retryable: true,
};

type Sent = { method: string; path: string; body: unknown };

/** The draft stream and routes for one holder; keep-live answers `keepReply`. */
function stubRoutes(keepReply: () => Response) {
  const sent: Sent[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input).replace(API_BASE, "");
      const method = init?.method ?? "GET";
      sent.push({ method, path, body: typeof init?.body === "string" ? JSON.parse(init.body) : null });
      if (path.endsWith("/script-draft/stream")) {
        const encoder = new TextEncoder();
        return new Response(
          new ReadableStream<Uint8Array>({
            start(controller) {
              for (const event of READY) controller.enqueue(encoder.encode(event));
              controller.close();
            },
          }),
          { status: 200, headers: { "content-type": "text/event-stream" } },
        );
      }
      if (path.endsWith("/keep-live")) return keepReply();
      if (method === "DELETE") return new Response(null, { status: 204 });
      if (method === "POST" && path.endsWith("/proposal")) return json({ id: "p2", status: "drafting" }, 202);
      return json({});
    }),
  );
  return sent;
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": status < 300 ? "application/json" : "application/problem+json" },
  });

function withQuery(children: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

async function pressKeep(holder: { kind: "campaign" | "inbound_line"; id: string }) {
  const { container } = render(withQuery(<ScriptDraftLive session={SESSION} holder={holder} proposalId="p1" />));
  const keep = await screen.findByRole("button", { name: "Keep" });
  await act(async () => {
    fireEvent.click(keep);
  });
  return container;
}

describe("other refusals of Keep", () => {
  it("a failure a retry can cure keeps Try again on Keep", async () => {
    stubRoutes(() => json(UNAVAILABLE, 503));
    await pressKeep({ kind: "campaign", id: "c1" });
    const keep = await screen.findByRole("button", { name: "Keep" });
    await vi.waitFor(() => expect(keep.getAttribute("data-status")).toBe("error"));
    expect(keep.textContent).toContain("Try again");
  });

  it("a final refusal keeps Keep's own label", async () => {
    stubRoutes(() =>
      json({ type: "urn:calevate:conflict/draft_not_ready", detail: "Not this draft.", kind: "conflict", retryable: false }, 409),
    );
    await pressKeep({ kind: "campaign", id: "c1" });
    const keep = await screen.findByRole("button", { name: "Keep" });
    await vi.waitFor(() => expect(keep.getAttribute("data-status")).toBe("error"));
    expect(keep.textContent).not.toContain("Try again");
  });
});

describe("ActionButton's error face", () => {
  it("says Try again only while a retry could help", () => {
    const { rerender } = render(<ActionButton status="error">Save</ActionButton>);
    expect(screen.getByRole("button", { name: "Save" }).textContent).toContain("Try again");
    rerender(
      <ActionButton status="error" retryable={false}>
        Save
      </ActionButton>,
    );
    expect(screen.getByRole("button", { name: "Save" }).textContent).not.toContain("Try again");
  });
});
