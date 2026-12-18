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
//
// Senders that sign the URL itself (Plivo) will not verify after forwarding; their
// applications are moved to the new address on rename day instead
// (runbooks/whyb-cutover.md, scripts/refresh_plivo_addresses.py).

const OLD_ROOT = "calevate.tech";
const NEW_ROOT = "whybvoice.com";

export default {
  async fetch(request) {
    const url = new URL(request.url);
    if (!url.hostname.endsWith(OLD_ROOT)) {
      return new Response("Not found", { status: 404 });
    }
    url.hostname = url.hostname.slice(0, -OLD_ROOT.length) + NEW_ROOT;
    // `redirect: "manual"` so a 3xx from us goes back to the sender as it is, rather than the
    // Worker re-sending a signed body somewhere the sender never named.
    return fetch(new Request(url.toString(), request), { redirect: "manual" });
  },
};
