// Forwards machine traffic sent to the old domain to the same path on whybvoice.com.
//
// Lead-source addresses clients pasted into their forms and portals, Meta lead-ad
// subscriptions, and callbacks registered with vendors before the rename still name
// calevate.tech. A redirect does not carry them: most senders do not follow a redirect on a
// POST, and Meta does not re-verify. So this Worker, on the calevate.tech zone, re-sends each
// request to the new host with its method, headers and body unchanged, and returns our answer.
//
// Routes (calevate.tech zone): `hooks.calevate.tech/*` and `api.calevate.tech/hooks/*`.
// Everything else on the old domain is a browser redirect (docs/rebrand/MANUAL-TASKS.md E1).
// The host and path are checked here as well, so a wider route added later cannot turn this
// into a proxy for the rest of the API.
//
// A bridge, not a home: Cloudflare sends a Worker's requests to another zone from one shared
// address, so everything arriving this way shares one rate-limit bucket at our nginx and the
// sender's own address is lost from our logs. Remove the routes once senders are re-pointed
// (MANUAL-TASKS E4). Senders that sign the URL itself (Plivo) do not verify after forwarding;
// their applications are moved on rename day instead (scripts/refresh_plivo_addresses.py).

const HOSTS = {
  "hooks.calevate.tech": { to: "hooks.whybvoice.com", path: "/" },
  "api.calevate.tech": { to: "api.whybvoice.com", path: "/hooks/v1/" },
};

export default {
  async fetch(request) {
    const url = new URL(request.url);
    const route = HOSTS[url.hostname];
    if (!route || !url.pathname.startsWith(route.path)) {
      return new Response("Not found", { status: 404 });
    }
    url.hostname = route.to;
    // `redirect: "manual"` so a 3xx from us goes back to the sender as it is, rather than the
    // Worker re-sending a signed body somewhere the sender never named.
    return fetch(new Request(url.toString(), request), { redirect: "manual" });
  },
};
