/*
 * Calevate's service worker: phone alerts only (D-1054).
 *
 * It does one thing: show the alert the server pushed (`apps/workers/push_alerts`), and open the
 * console where a tap points. It caches nothing and intercepts no request, so it cannot serve a
 * stale page or hold a response the network would have refused.
 *
 * Every push shows a notification (the subscription is `userVisibleOnly`, which Chrome and
 * Safari require and which they enforce by revoking a worker that stays silent). A message that
 * cannot be read still shows a plain one.
 *
 * `tag` is the alert's own key, and `renotify` is left off: a second copy of the same alert
 * (a retried send) replaces the first without buzzing again.
 */

const FALLBACK = { title: "Calevate", body: "Something needs you. Open your dashboard.", url: "/c", tag: "calevate" };

/** Only a path on this origin under the console; anything else opens the console's front door. */
function safePath(value) {
  if (typeof value !== "string" || !value.startsWith("/c/") || value.startsWith("//")) return "/c";
  try {
    const url = new URL(value, self.location.origin);
    return url.origin === self.location.origin ? url.pathname + url.search : "/c";
  } catch {
    return "/c";
  }
}

self.addEventListener("install", () => {
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener("push", (event) => {
  let message = FALLBACK;
  try {
    const data = event.data ? event.data.json() : null;
    if (data && typeof data.title === "string") {
      message = {
        title: data.title.slice(0, 120),
        body: typeof data.body === "string" ? data.body.slice(0, 240) : "",
        url: safePath(data.url),
        tag: typeof data.tag === "string" ? data.tag.slice(0, 120) : FALLBACK.tag,
      };
    }
  } catch {
    message = FALLBACK;
  }
  event.waitUntil(
    self.registration.showNotification(message.title, {
      body: message.body,
      tag: message.tag,
      icon: "/icons/icon-192.png",
      badge: "/icons/badge-96.png",
      data: { url: message.url },
    }),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const path = safePath(event.notification.data && event.notification.data.url);
  event.waitUntil(
    (async () => {
      const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
      const open = windows.find((client) => new URL(client.url).origin === self.location.origin);
      if (open) {
        // `navigate` rejects for a window this worker does not control (a tab opened with a
        // hard reload, or before the worker was installed); open the alert in a new one then.
        try {
          await open.focus();
          await open.navigate(path);
          return;
        } catch {
          // Falls through to a new window.
        }
      }
      await self.clients.openWindow(path);
    })(),
  );
});
