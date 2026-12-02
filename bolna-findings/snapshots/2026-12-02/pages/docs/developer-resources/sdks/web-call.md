> ## Documentation Index
> Fetch the complete documentation index at: https://www.bolna.ai/docs/llms.txt
> Use this file to discover all available pages before exploring further.

# Web Call SDK

> Drop live, spoken conversations with a Bolna voice agent into any web page. One class, six events, no telephony expertise required.

> [!NOTE]
>
> `@bolna/web-call` · **v3.0.1** · [npm](https://www.npmjs.com/package/@bolna/web-call) · Source: [github.com/bolna-ai/web-call](https://github.com/bolna-ai/web-call)

## Overview

The Web Call SDK connects a browser tab directly to a Bolna voice agent for a live, two-way conversation. You render your own UI, and the SDK handles everything else: asking for mic access, connecting the call, and cleaning up when it ends.

You get a small state machine, six events, and a handful of methods. No telephony or real-time-audio background required.

```mermaid theme={"system"}
sequenceDiagram
    participant Browser as Browser (SDK)
    participant Agent as Bolna Voice AI (your agent)
    Browser->>Agent: 1. start()
    Note over Browser: Handles mic access, and audio quality
    Agent-->>Browser: 2. live, two-way audio
```

## Install

```bash npm theme={"system"}
npm install @bolna/web-call
```

```javascript import theme={"system"}
import { BolnaWebCall } from "@bolna/web-call";
```

**CDN / plain `<script>`.** No bundler needed. This exposes `window.BolnaWebCall`:

```html theme={"system"}
<script src="https://cdn.jsdelivr.net/gh/bolna-ai/web-call@v3.0.1/dist/bolna-web-call.min.js"></script>
<script>
  const call = new BolnaWebCall({ sessionUrl: "/api/bolna-session" });
</script>
```

## Set up your backend

The browser side of this SDK never sees your Bolna API key (the `bn-…` key). Anyone reading your page source could lift a key that's exposed client-side and place calls on your account, so the SDK is built so that key never has a reason to be there.

Instead, the browser requests a **short-lived, single-use call session** from your own backend: a set of connection credentials that expire in roughly 120 seconds and are consumed the moment the first call uses them.

```mermaid theme={"system"}
sequenceDiagram
    participant Browser
    participant Backend as Your backend
    participant Bolna as Bolna mint endpoint
    Browser->>Backend: POST /api/bolna-session
    Backend->>Bolna: mint session (your bn- key)
    Bolna-->>Backend: session credentials
    Backend-->>Browser: ephemeral session<br/>(~120s TTL, TURN creds)
```

Your backend route is a thin proxy. It calls Bolna's session-mint endpoint with your key server-side, then returns the JSON unchanged:

```javascript Node/Express theme={"system"}
// put YOUR auth in front of this route
app.use(express.json());

app.post("/api/bolna-session", async (req, res) => {
  const r = await fetch("https://api.bolna.ai/web-call/session", {
    method: "POST",
    headers: {
      Authorization: `Bearer ${process.env.BOLNA_API_KEY}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      agent_id: process.env.BOLNA_AGENT_ID,
      user_data: req.body.user_data, // forwarded from the browser's userData
    }),
  });
  res.status(r.status).json(await r.json());
});
```

> [!NOTE]
>
> In `sessionUrl` mode, the SDK POSTs `{ "user_data": {...} }` to this route automatically whenever you set `userData`. Your route must forward it to Bolna's mint endpoint, like above — if it doesn't, `userData` is silently dropped and never reaches the agent.

> [!NOTE]
>
> **Why there's no `apiKey` option:** the SDK deliberately can't take a Bolna API key. A minted session expires in about 2 minutes, and its credential is consumed by the first call, so leaking one buys an attacker almost nothing.

## Quickstart

Once your backend exposes a session-minting route, the browser side comes down to three steps: create the call, listen for the events you care about, and start it from a click handler.

```javascript theme={"system"}
import { BolnaWebCall } from "@bolna/web-call";

const call = new BolnaWebCall({ sessionUrl: "/api/bolna-session" });

call.on("call-start", () => console.log("agent connected"));
call.on("call-end", ({ reason }) => console.log("ended:", reason));
call.on("error", (e) => console.error(e.code, e.message));

// must run from a user gesture (click handler): browsers block autoplay otherwise
button.onclick = () => call.start();
```

## Passing user data

Just like telephony's [`/call`](https://www.bolna.ai/docs/api-reference/calls/make) endpoint, you can pass per-call `userData` that gets substituted into the agent's prompt and welcome message — a `{{name}}` or `{{order_id}}` in your prompt becomes the caller's actual name or order number for that call.

Set it once in the constructor to apply it to every call from that instance, or pass it to `start()` to set or override it for a single call:

```javascript theme={"system"}
// applies to every call from this instance
const call = new BolnaWebCall({
  sessionUrl: "/api/bolna-session",
  userData: { name: "Asha", order_id: "ORD-4521" },
});

// or set/override it for just this call
call.start({ userData: { name: "Asha", order_id: "ORD-4521" } });
```

> [!WARNING]
>
> **How `userData` reaches the agent depends on your session source:**
>
> * **`sessionUrl`** — the SDK POSTs `{ "user_data": {...} }` to your session endpoint automatically. Your backend route must forward that field to Bolna's mint endpoint unchanged (see the note under [Set up your backend](#set-up-your-backend)) or the variables are silently dropped.
> * **`getSession` / `session`** — the SDK has no request of its own to inject `userData` into. You own the mint call, so you must include `user_data` in your own mint POST yourself:
>
> ```javascript theme={"system"}
> const call = new BolnaWebCall({
>   getSession: async () => {
>     const r = await fetch("/api/bolna-session", {
>       method: "POST",
>       headers: { "Content-Type": "application/json" },
>       body: JSON.stringify({ user_data: { name: "Asha", order_id: "ORD-4521" } }),
>     });
>     return r.json();
>   },
> });
> ```
>
> There's no error or warning if you skip this — the call just connects without the variables substituted.

### Nested JSON values

`userData` values can be whole JSON objects or arrays, not just strings. Double-brace `{{ }}` tokens in the prompt reach inside them with dotted paths:

```javascript theme={"system"}
call.start({
  userData: {
    customer: { name: "Asha", tier: "gold" },
    orders: [{ id: "ORD-4521", status: "shipped" }],
  },
});
```

```
Hi {{customer.name}}! Your order {{orders.0.id}} is {{orders.0.status}}.
```

The first path segment must be a top-level `userData` key (`{{customer.name}}` works because `customer` is a key; `{{data.customer.name}}` would not resolve), and `{{key}}` alone renders the whole object as JSON. Full syntax and rules: [Adding Variables](https://www.bolna.ai/docs/prompting/using-context.md#nested-json-variables).

> [!NOTE]
>
> `userData` is a JSON object, capped at 50 KB. A mint request over that limit is rejected with a 400. It's stored on the call record and shown in call history, so don't put secrets in it.

## Start in a chosen language

For a [multilingual agent](https://www.bolna.ai/docs/customizations/multilingual-languages-support), the session mint accepts the same `agent_data.language` as [`/call`](https://www.bolna.ai/docs/api-reference/calls/make), so a web call can start in any language the agent has configured instead of its default one. Add it to your backend's mint request:

```javascript theme={"system"}
body: JSON.stringify({
  agent_id: process.env.BOLNA_AGENT_ID,
  user_data: req.body.user_data,
  agent_data: { language: "hi" },
}),
```

Alternatively, set `agent_language` in `userData` from the browser (`userData: { agent_language: "hi" }`); it reaches the agent through `user_data` like any other variable.

`language` is the only `agent_data` key web calls accept. The mint returns a `400` for any other key, for a language the agent doesn't have, for a single-language agent, or when `agent_data.language` and `user_data.agent_language` name different languages. See [Start a call in a chosen language](https://www.bolna.ai/docs/customizations/start-call-in-language.md) for what changes when a call starts in another language.

## Starter templates and API reference

> [card] [Starter templates](https://www.bolna.ai/docs/developer-resources/sdks/web-call-templates.md)
>
> Copy-paste Next.js and plain HTML + Node starting points.

> [card] [SDK API reference](https://www.bolna.ai/docs/developer-resources/sdks/web-call-api.md)
>
> Constructor options, methods, events, call states, errors and the session shape.

## Using it with React

The SDK has no framework binding. Wrap it in a hook that creates one instance per component and tears it down on unmount:

```javascript theme={"system"}
import { useEffect, useRef, useState, useCallback } from "react";
import { BolnaWebCall } from "@bolna/web-call";

function useBolnaCall(sessionUrl) {
  const callRef = useRef(null);
  const [state, setState] = useState("idle");
  const [error, setError] = useState(null);

  const start = useCallback(() => {
    const call = new BolnaWebCall({ sessionUrl });
    call.on("state-change", setState);
    call.on("error", setError);
    callRef.current = call;
    return call.start();
  }, [sessionUrl]);

  const stop = useCallback(() => callRef.current?.stop(), []);

  useEffect(() => () => { callRef.current?.stop(); }, []); // hang up on unmount

  return { state, error, start, stop };
}
```

> [!WARNING]
>
> Call `start()` from the `onClick` of the button that triggered it, not from inside a `useEffect`, so the browser still counts it as a user gesture.

## Behavior notes

* **One call at a time per instance.** A second `start()` while a call is live rejects with `already_active` instead of double-dialing.
* **Sessions are fetched inside `start()`,** per call, so the short credential TTL never has a chance to lapse. Nothing is written to `localStorage`.
* **Echo cancellation is on by default.** Leave it on; headphones give the cleanest result.
* **Closing or navigating the tab hangs up automatically** (via `pagehide`), so abandoned calls free their concurrency slot immediately instead of waiting for a server-side timeout.
* **All audio is encrypted automatically.** Nothing to configure.
* **`userData` passed to `start(opts)` takes precedence over the constructor's `userData`** for that call only; the instance-level value is unaffected and still applies to the next `start()`.

## Migrating from v1

The v1 library (`bolna-webcall-library.js`, raw WebSocket + 16kHz PCM) still works, and existing jsDelivr pins keep resolving, so nothing breaks if you don't migrate. New integrations should start on the current version:

* Standard WebRTC (Opus + jitter buffer) instead of a raw audio WebSocket.
* Ephemeral, single-use sessions instead of handling a long-lived key in the client.
* A typed event emitter and explicit `CallState` machine instead of ad hoc callbacks.

## FAQ

> [accordion] Nothing happens when I call start(). What should I check?
>
> Check the `error` event first. `start()`'s promise rejects, so an unhandled rejection is a common reason it looks silent. Log `e.code` and `e.message` to see what actually failed.

> [accordion] Why do I get autoplay\_blocked?
>
> The browser only allows audio playback that originates from a user gesture. Make sure the element handler that calls `start()` is the direct result of a click, not a promise callback, timer, or effect.

> [accordion] Why do calls connect slowly on some networks?
>
> Connection setup can be slow on networks that force every candidate through TURN over TCP/TLS. If you're testing on a restrictive network, set `iceTransportPolicy: "relay"` to confirm TURN itself works, then leave it unset (`"all"`) in production so most calls use the faster path.

> [accordion] Why am I seeing at\_capacity during load testing?
>
> This is your account's concurrent web-call limit, not a per-browser limit. Check `error.scope`: `"customer"` means your account's cap, `"global"` means Bolna's platform-wide cap.

> [accordion] I set userData but the agent isn't using it. Why?
>
> It depends on your session source. In `sessionUrl` mode, check that your backend route actually forwards the `user_data` field from its request body to Bolna's mint endpoint — the SDK sends it, but a proxy that ignores the body will drop it silently. In `getSession`/`session` mode, the SDK never sees your mint request at all, so you must add `user_data` to that POST yourself. Either way, there's no error thrown — the call just connects without the variables substituted. See [Passing user data](#passing-user-data).

## Next steps

> [card] [Starter templates](https://www.bolna.ai/docs/developer-resources/sdks/web-call-templates.md)

> [card] [SDK API reference](https://www.bolna.ai/docs/developer-resources/sdks/web-call-api.md)


This documentation is built and hosted on [Mintlify](https://mintlify.com), a developer documentation platform.