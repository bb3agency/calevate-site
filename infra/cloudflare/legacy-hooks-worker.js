// Forwards machine traffic sent to the old domain to the same path on whybvoice.com.
//
// Lead-source addresses clients pasted into their forms and portals, Meta lead-ad
// subscriptions, callbacks registered with vendors and public-API integrations written before
// the rename still name calevate.tech. A redirect does not carry them: most senders do not
// follow a redirect on a POST, and HTTP clients drop `Authorization` when the host changes.
// So this Worker, on the calevate.tech zone, re-sends each request to the new host with its
// method, headers and body unchanged, and returns our answer.
//
// It also answers the old consoles' `sw.js` with a worker that unsubscribes and removes
// itself. Without that, a phone that turned alerts on at the old address keeps that
// subscription forever (a browser refuses a redirected service-worker script, so the old one
// never updates), and once its owner turns alerts on at the new address every alert arrives
// twice. After the unsubscribe our next send gets 410 and the row is deleted.
//
// Routes (calevate.tech zone): `hooks.calevate.tech/*`, `api.calevate.tech/hooks/*`,
// `api.calevate.tech/api/v1/*`, `app.calevate.tech/sw.js`, `admin.calevate.tech/sw.js`.
// Everything else on the old domain is a browser redirect (docs/rebrand/MANUAL-TASKS.md E1).
// The host and path are checked here as well, so a wider route added later cannot turn this
// into a proxy for the rest of the API.
//
// A bridge, not a home: Cloudflare sends a Worker's requests to another zone from one shared
// address, so everything arriving this way shares one rate-limit bucket at our nginx and the
// sender's own address is lost from our logs. Remove the forwarding routes once senders are
// re-pointed (MANUAL-TASKS E4). Senders that sign the URL itself (Plivo) do not verify after
// forwarding; their applications are moved with scripts/refresh_plivo_addresses.py
// (runbooks/whyb-cutover.md step 11b).

const FORWARD = {
  "hooks.calevate.tech": { to: "hooks.whybvoice.com", paths: ["/"] },
  "api.calevate.tech": { to: "api.whybvoice.com", paths: ["/hooks/v1/", "/api/v1/"] },
};

const CONSOLES = new Set(["app.calevate.tech", "admin.calevate.tech"]);

const RETIRE_WORKER = `self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const subscription = await self.registration.pushManager.getSubscription();
      if (subscription) await subscription.unsubscribe();
      await self.registration.unregister();
    })(),
  );
});
`;

export default {
  async fetch(request) {
    const url = new URL(request.url);
    if (CONSOLES.has(url.hostname) && url.pathname === "/sw.js") {
      return new Response(RETIRE_WORKER, {
        headers: { "content-type": "text/javascript", "cache-control": "no-store" },
      });
    }
    const route = FORWARD[url.hostname];
    if (!route || !route.paths.some((path) => url.pathname.startsWith(path))) {
      return new Response("Not found", { status: 404 });
    }
    url.hostname = route.to;
    // `redirect: "manual"` so a 3xx from us goes back to the sender as it is, rather than the
    // Worker re-sending a signed body somewhere the sender never named.
    return fetch(new Request(url.toString(), request), { redirect: "manual" });
  },
};
