import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { runInNewContext } from "node:vm";

import { describe, expect, it, vi } from "vitest";

/**
 * `public/sw.js` run as the browser runs it: a classic script whose `self` is the worker
 * scope. Only the notification tap is exercised here; the push handler is a straight mapping.
 */

const SOURCE = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), "../public/sw.js"), "utf8");
const ORIGIN = "https://app.calevate.tech";

type Listener = (event: unknown) => void;

function loadWorker(windows: unknown[]) {
  const listeners = new Map<string, Listener>();
  const clients = {
    matchAll: vi.fn(async () => windows),
    openWindow: vi.fn(async () => null),
    claim: vi.fn(async () => undefined),
  };
  const self = {
    location: { origin: ORIGIN },
    clients,
    registration: { showNotification: vi.fn(async () => undefined) },
    skipWaiting: vi.fn(),
    addEventListener: (type: string, listener: Listener) => listeners.set(type, listener),
  };
  runInNewContext(SOURCE, { self, URL });
  return { clients, tap: listeners.get("notificationclick")! };
}

async function tapNotification(tap: Listener, url: string) {
  let work: Promise<unknown> = Promise.resolve();
  tap({
    notification: { close: vi.fn(), data: { url } },
    waitUntil: (promise: Promise<unknown>) => {
      work = promise;
    },
  });
  await work;
}

describe("the service worker's notification tap", () => {
  it("takes an open console window to the alert's page", async () => {
    const tab = { url: `${ORIGIN}/c/acme`, focus: vi.fn(async () => tab), navigate: vi.fn(async () => tab) };
    const { clients, tap } = loadWorker([tab]);
    await tapNotification(tap, "/c/acme/leads/l1");
    expect(tab.focus).toHaveBeenCalled();
    expect(tab.navigate).toHaveBeenCalledWith("/c/acme/leads/l1");
    expect(clients.openWindow).not.toHaveBeenCalled();
  });

  it("opens the alert's page when the open window is not one this worker controls", async () => {
    // `WindowClient.navigate` rejects with a TypeError for a client the worker does not
    // control (a tab opened with a hard reload, or before the worker was installed).
    const tab = {
      url: `${ORIGIN}/c/acme`,
      focus: vi.fn(async () => tab),
      navigate: vi.fn(async () => {
        throw new TypeError("not controlled");
      }),
    };
    const { clients, tap } = loadWorker([tab]);
    await tapNotification(tap, "/c/acme/leads/l1");
    expect(clients.openWindow).toHaveBeenCalledWith("/c/acme/leads/l1");
  });

  it("never sends a tap outside the console", async () => {
    const { clients, tap } = loadWorker([]);
    await tapNotification(tap, "//evil.example/c/x");
    expect(clients.openWindow).toHaveBeenCalledWith("/c");
  });
});
