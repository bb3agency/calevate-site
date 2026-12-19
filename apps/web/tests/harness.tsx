import { QueryClient, QueryClientProvider, onlineManager } from "@tanstack/react-query";
import { act, render, type RenderResult } from "@testing-library/react";
import type { ReactElement } from "react";
import { expect, vi } from "vitest";

import { LANGUAGE_NAMES } from "@/lib/languageNames";
import type { CallingNumberDeclaration } from "@/lib/api/autodialerNotice";
import { clearImpersonationGrants } from "@/lib/api/admin";
import { DEFAULT_CAMPAIGN_LIMITS } from "@/lib/api/campaigns";
import { dismissStepUpPrompt } from "@/lib/authn/stepUpPrompt";
import { API_BASE } from "@/lib/api/client";
import { PaperworkProvider } from "@/components/paperwork/PaperworkDialog";
import { ClientRealmProvider } from "@/lib/api/session";
import { adminAuthn } from "@/lib/authn/adminAuthn";
import { clientAuthn } from "@/lib/authn/clientAuthn";
import { BUSINESS_TYPES_PATH } from "@/lib/businessTypes";
import { SIGNUP_TERMS_PATH } from "@/lib/api/signup";

import { BUSINESS_TYPES_FIXTURE } from "./businessTypesFixture";
import { SIGNUP_TERMS_FIXTURE } from "./signupTermsFixture";
import { recordUnanswered } from "./unansweredRoutes";

export { allowUnansweredRoutes } from "./unansweredRoutes";

/**
 * Render a `/c/[slug]` screen the way the browser does — REAL provider, REAL session,
 * REAL `apiRequest`, with the network as the only thing replaced.
 *
 * The seam is `fetch`, deliberately. `client.ts` is the one place the app calls it, and
 * it is where the auth header, the org header and problem+json handling live; stubbing
 * the query hooks instead would skip all of that and test a mock's opinion of the API.
 * Stubbing `fetch` means a test that passes has exercised the whole path from the route
 * table to the sentence on screen.
 *
 * Routes are keyed by the path `apiRequest` is given, so they read as the API's own
 * paths. An unrouted request throws rather than 404s, AND fails the test once it ends
 * (`unansweredRoutes.ts`): an unstubbed endpoint is a hole in the test's premise, and a
 * test should say so instead of quietly rendering an error state that happens to contain
 * the string it was looking for.
 */
export type Routes = Record<string, unknown>;

/** A route that decides from the request it was given. See `stubApi`. */
export type RouteAnswer = (call: ApiCall) => unknown;

/**
 * The LENS a leads request carried, wherever the route puts it.
 *
 * The list, the export and the bulk action take it in a BODY: it holds the search term,
 * the server matches that against `leads.phone_e164`, and a phone number in a request
 * line is a phone number in nginx's access log (hard rule 6 — the same judgement
 * `POST /v1/dnc/check` was built on). The facet rail is the one leg still on a GET and is
 * deliberately sent no search term at all, so this reads the query string there.
 *
 * One helper rather than one per suite, because the assertions it serves are MIRRORING
 * assertions — "the file's filters are the table's filters" — and a comparison written
 * two different ways is one that can pass while the two differ.
 */
export function lensOf(call: ApiCall): Record<string, unknown> {
  if (call.body !== null) return JSON.parse(call.body) as Record<string, unknown>;
  const out: Record<string, unknown> = {};
  for (const [key, value] of new URLSearchParams(call.path.split("?")[1] ?? "")) {
    if (key === "f") {
      const existing = (out.f as string[] | undefined) ?? [];
      existing.push(value);
      out.f = existing;
    } else {
      out[key] = value;
    }
  }
  return out;
}

/**
 * A route that answers with an RFC-9457 problem instead of a 200.
 *
 * Several screens carry a failure branch that is a DECISION, not a fallback — the hold
 * queue must refuse to report "nobody is waiting" when it could not read the list, and
 * the launch panel must not render an empty blocker list under a dead button. Those
 * branches are only reachable through a non-2xx, and a route table that can only answer
 * 200 cannot reach them. Returning a malformed 200 instead would exercise a crash rather
 * than the error path.
 *
 * The media type matters: `client.ts` parses `problem+json` to build its `ApiError`, so
 * anything else would test a different branch than production takes.
 */
export class ProblemResponse {
  constructor(
    readonly status: number,
    readonly body: Record<string, unknown>,
    readonly headers: Record<string, string> = {},
  ) {}
}

/** An RFC-9457 refusal, as `apiRequest` will see it. */
export function problem(
  status: number,
  body: Record<string, unknown> = {},
  /** Extra response headers, e.g. `Retry-After` on a 429. */
  headers: Record<string, string> = {},
): ProblemResponse {
  return new ProblemResponse(status, body, headers);
}

/**
 * A route that never answers — the LOADING half of §52, which had no way to be reached.
 *
 * "Loading is a skeleton, failure is a refusal, and neither is a number, a state, or an
 * empty state" has three states in it and this table could only produce two: a 200 and a
 * `problem()`. Both SETTLE, so `isLoading` is false by the first assertion and a test
 * claiming to check the in-flight branch was really checking the settled one — the trick
 * of asserting before the first `await` works only while nothing on the screen suspends,
 * which stops being true the moment a route reads `use(params)` (see `adminRoute.tsx`).
 *
 * A pending fetch is the honest way to hold a query in `isLoading`, because it is what
 * the browser actually does. Nothing here resolves or rejects it: the promise is
 * abandoned when the test ends, which is also what a navigated-away-from page does.
 */
export class NeverAnswers {}

/**
 * A route whose request gets no reply at all — `fetch` rejecting with a `TypeError`, which
 * is what the browser does when the network or an intermediary drops it. The deliberate
 * form of what an unanswered route used to produce by accident.
 */
export class NoReply {}

export function noReply(): NoReply {
  return new NoReply();
}

/** A route that answers `204 No Content`, as a DELETE with nothing to return does. */
export class NoContent {}

export function noContent(): NoContent {
  return new NoContent();
}

/** A route that answers a 200 of `text/csv`, as the leads export does. */
export class CsvResponse {
  constructor(readonly body: string) {}
}

export function csv(body: string): CsvResponse {
  return new CsvResponse(body);
}

/**
 * The browser half of a file download, which jsdom does not implement: `URL.createObjectURL`
 * / `revokeObjectURL` are missing, and an anchor's `.click()` attempts a navigation jsdom
 * reports as "not implemented". For a suite whose screen downloads something it is not
 * asserting on; `leadsExportEncoding.test.tsx` captures the blob itself. Applies to the
 * whole file, which is isolated from every other.
 */
export function stubDownloads(): void {
  Object.assign(URL, { createObjectURL: vi.fn(() => "blob:test"), revokeObjectURL: vi.fn() });
  HTMLAnchorElement.prototype.click = function click() {};
}

/** A route stuck in flight, for asserting the skeleton rather than the settled state. */
export function stillLoading(): NeverAnswers {
  return new NeverAnswers();
}

/**
 * A never-answering route, as `fetch` produces one — abortable.
 *
 * The promise still never RESOLVES, which is the whole point of `stillLoading()`. What it
 * now also does is reject when the request is aborted, because that is what `fetch` does
 * and because a stub that silently ignores `init.signal` cannot exercise cancellation at
 * all — including the request deadline in `lib/api/client.ts`, whose only observable
 * behaviour is that a hung request eventually stops being hung.
 *
 * It rejects with the signal's own `reason` for the same fidelity: that is the error a
 * browser hands back, and it is what lets the transport tell its own deadline apart from
 * a caller's cancellation.
 */
function neverAnswers(signal: AbortSignal | null | undefined): Promise<Response> {
  return new Promise<Response>((_resolve, reject) => {
    if (!signal) return;
    if (signal.aborted) {
      reject(signal.reason);
      return;
    }
    signal.addEventListener("abort", () => reject(signal.reason), { once: true });
  });
}

/**
 * The THIRD state §52 did not name: a query TanStack never started.
 *
 * `stillLoading()` above closed the in-flight gap and left this one, and the two are not
 * the same branch. With the default `networkMode: "online"` (which `providers.tsx` keeps),
 * query-core does not run a fetch it believes cannot succeed — `query.js` sets
 * `fetchStatus: canFetch(networkMode) ? "fetching" : "paused"`, and `canFetch("online")`
 * is `onlineManager.isOnline()`. A PAUSED query reports `isPending === true`,
 * `isFetching === false` and therefore **`isLoading === false`**, with `error === null`
 * and `data === undefined`.
 *
 * So a `isLoading ? <Skeleton/> : error ? <Refusal/> : …` ladder takes neither arm and
 * renders its data branch on nothing. `client.ts` calls a console tab open across a
 * dropped connection "the normal case, not an edge", and six screens stated an empty
 * state as a fact in it.
 *
 * This flips the REAL switch rather than mocking a hook, so what a test exercises is the
 * library's own pause, exactly as a lost connection produces it. `setup.ts` puts the
 * browser back online after every test — before which `cleanup()` has already unmounted,
 * so nothing resumes into a torn-down tree.
 */
export function browserOffline(): void {
  onlineManager.setOnline(false);
}

/** One request the screen made, as the network saw it. */
export interface ApiCall {
  url: string;
  path: string;
  method: string;
  body: string | null;
  headers: Record<string, string>;
}

/**
 * The D-22 view-as grant mint — answered by DEFAULT when a route table does not.
 *
 * `viewAsSession()` now mints a short-lived grant before it can read anything from a
 * client surface (lib/api/admin.ts), so every admin screen that reads through
 * impersonation makes this call. Answering it here rather than in ~10 route tables is
 * the same judgement `setup.ts` makes about `next/navigation`: it is infrastructure the
 * screen under test did not ask for, and repeating it would bury each test's actual
 * premise. A test that cares about the grant flow itself puts its own entry in the
 * table and that entry wins — `adminImpersonationGrant.test.tsx` does exactly that.
 *
 * A FALLBACK, NOT A MERGE, and the difference is not stylistic: `{ ...routes, ... }`
 * would have been the obvious way to seed it, and it EVALUATES GETTERS. Several suites
 * define a route as `get "PATCH /v1/leads/lead-1001"()` so one endpoint can answer
 * differently on a retry, and spreading froze the first answer forever — a test asserting
 * a recovery path silently stopped being able to recover. So the table is never copied.
 *
 * The expiry is far enough out that no test races the console's refresh margin.
 */
const GRANT_ROUTE = "POST /v1/admin/impersonation-grants";
const PIN_LISTS = new Set(["GET /v1/copilot/pins", "GET /v1/admin/copilot/pins"]);

export const CALLING_NUMBERS_PATH = "/v1/compliance/autodialer-notice";

/**
 * The calling-number declaration (D-941) for an account with nothing to declare: no agent
 * places calls, so the card renders nothing and the launch screen shows no reminder. Verify
 * your business and every campaign's launch panel read it, so a test not about it gets this.
 */
export const CALLING_NUMBERS_NOT_APPLICABLE = {
  recorded: false,
  state: null,
  notified_on: null,
  declared_clis: [],
  attested: false,
  attested_version: null,
  effective: false,
  rented_numbers: [],
  confirmed_clis: [],
  unconfirmed_rented: [],
  undeclared_clis: [],
  applies: false,
  enforced_from: "2026-11-17",
  enforced: false,
  blocker: null,
  attestation_version: 2,
  attestation_text: "On behalf of this business I confirm the numbers listed.",
  attestation_sha256: "a".repeat(64),
} satisfies CallingNumberDeclaration;

/** `GET /v1/ops/engine-health` on an ordinary day. */
export const ENGINE_ANSWERING = {
  engine: "bolna",
  held: false,
  held_since: null,
  hold_after_dial_failures: 2,
  run_is_outage: false,
  run_since: null,
  consecutive_failures: 0,
  outage_after_failures: 3,
  last_failure_at: null,
  last_kind: null,
  last_error: null,
  last_route: null,
  last_answer_at: null,
  recovered_at: null,
  window_minutes: 5,
  spike_threshold: 10,
  window_server_errors: 0,
  window_unreachable: 0,
  alarm_open_since: null,
};

function defaultGrant(): Record<string, unknown> {
  return {
    slug: "stub",
    grant: "stub-view-as-grant",
    expires_at: new Date(Date.now() + 15 * 60_000).toISOString(),
  };
}

export function stubApi(routes: Routes): ApiCall[] {
  // Both realm runtimes hold a result cache and a generation counter as MODULE state
  // (§5.2's single-flight), and state that survives a test is state one test hands
  // another. Reset here rather than in each `beforeEach` so no suite can forget.
  adminAuthn.reset();
  clientAuthn.reset();
  // Grants are cached per slug in a module-level map, so without this a grant minted by
  // one test would be reused by the next — silently changing how many requests the next
  // test's screen makes, depending on file order. Cleared where the network is replaced,
  // because that is what the cache is a cache of.
  clearImpersonationGrants();
  // Same argument, third piece of module state: a step-up prompt left open by one test
  // would be open when the next one renders the admin shell, and every caller waiting on
  // it would still be waiting. Dismissing settles them `false`, which is the outcome that
  // makes a leaked ask fail loudly rather than resolve into a test that never asked.
  dismissStepUpPrompt();
  const calls: ApiCall[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      const path = url.startsWith(API_BASE) ? url.slice(API_BASE.length) : url;
      // UpdateWatcher asks the web server (not the API) which build it runs. Not a screen's
      // request, so it is answered here, kept out of `calls`, and a 404 means "no newer
      // build", which keeps the page from reloading itself under test.
      if (path.startsWith("/version.json")) return new Response(null, { status: 404 });
      calls.push({
        url,
        path,
        method: init?.method ?? "GET",
        body: typeof init?.body === "string" ? init.body : null,
        headers: (init?.headers ?? {}) as Record<string, string>,
      });
      // A route may be keyed by path alone, or by `"<METHOD> <path>"` when one path
      // answers differently per verb — `/v1/lead-sources` is a list on GET and a
      // creation on POST, and a path-only table would have to answer both with one
      // object that is honestly neither. The method-scoped key wins when present.
      const method = init?.method ?? "GET";
      const scoped = `${method} ${path}`;
      // `Object.hasOwn`, not `path in routes`: `in` walks the prototype chain, so a
      // path of "/constructor" would resolve to a function and the stub would answer a
      // request it was never given. The same defect this suite exists to catch.
      const key = Object.hasOwn(routes, scoped) ? scoped : path;
      if (!Object.hasOwn(routes, key)) {
        if (scoped === GRANT_ROUTE) return jsonResponse(defaultGrant());
        // Both homes read their pinned charts (D-934); a test that is not about them gets
        // a home with none, which renders nothing.
        if (PIN_LISTS.has(scoped)) return jsonResponse({ pins: [], max_pins: 12 });
        if (scoped === `GET ${CALLING_NUMBERS_PATH}`) return jsonResponse(CALLING_NUMBERS_NOT_APPLICABLE);
        // BOTH REALMS' SESSION RESTORE, answered by default (D-177) — the same shape as
        // the grant above and for the same reason. Every `/admin` and `/c/<slug>` screen
        // now sits under a session gate, so a harness that did not answer this would
        // render the signed-out screen for the whole suite: hundreds of tests failing on
        // a fact none of them is about. A test that WANTS the signed-out or
        // half-authenticated branch (`authnGuards.test.tsx`) names the route in its own
        // table, which takes precedence — this is a fallback, never an override.
        if (Object.hasOwn(DEFAULT_SESSIONS, scoped)) {
          return jsonResponse(DEFAULT_SESSIONS[scoped]);
        }
        // THE ACCOUNT'S OWN EXAMPLES (D-827), answered "none written yet" by default: every
        // screen that shows a placeholder reads them, and none yet is what makes it show the
        // per-trade table every existing assertion was written against. A test about the
        // generated examples names the route itself.
        if (scoped === "GET /v1/business-copy") return jsonResponse(NO_BUSINESS_COPY);
        // THE BUSINESS'S STAGE NAMES AND SAVED CONTACT COLUMNS, answered "none of its own" by
        // default: every screen with a stage on it reads the names, and the contact editor reads
        // the columns. A test about either names the route itself.
        if (scoped === "GET /v1/lead-stages") return jsonResponse(PLATFORM_LEAD_STAGES);
        if (scoped === "GET /v1/lead-stages/suggestions") return jsonResponse({ suggestions: [] });
        if (scoped === "GET /v1/contact-import/columns") return jsonResponse({ columns: [] });
        // HELP AND THE SHELL (W12.3, W12.6, W7.3), answered with the quiet defaults: no support
        // contact set, a login in one business, and nobody remembered. A test about one names
        // its route.
        if (scoped === "GET /v1/help/contact") return jsonResponse({ available: false, phone: null, hours: null });
        if (scoped === "GET /v1/auth/client/accounts") return jsonResponse({ accounts: [], more: false });
        if (scoped === "GET /v1/compliance/remembered-callers") {
          return jsonResponse({ memory_on: false, callers: [], more: false, limit: 200 });
        }
        // THE BUSINESS TYPES (`whyb_shared/verticals.json`), answered as shipped: every
        // business-type picker and label reads them. A test about the list names the route.
        if (scoped === `GET ${BUSINESS_TYPES_PATH}`) return jsonResponse(BUSINESS_TYPES_FIXTURE);
        // THE SIGNUP TICKS' TEXTS, answered as the server shapes them: the signup form reads
        // them on mount. A test about a stale or failed read names the route.
        if (scoped === `GET ${SIGNUP_TERMS_PATH}`) return jsonResponse(SIGNUP_TERMS_FIXTURE);
        // PIP'S NOTES (D-936), answered "nothing noticed" by default: the dashboard reads them.
        // A test about the notes names the route itself.
        if (scoped === "GET /v1/copilot/notes") {
          return jsonResponse({ notes: [], unread: 0 });
        }
        // THE LANGUAGES AN ACCOUNT MAY GIVE AN AGENT (D-855), answered with the three every
        // account is offered: every language picker reads them. A test about a staged
        // language being switched on names the route itself.
        // WHETHER PIP IS ON, answered "on" by default: the Knowledge page reads it to say what Pip
        // being off leaves an agent unable to find.
        if (scoped === "GET /v1/copilot/consent") {
          return jsonResponse({
            status: "accepted",
            version: "1",
            text: "",
            text_sha256: "",
            can_accept: true,
            can_withdraw: true,
            accepted_at: null,
            withdrawn_at: null,
          });
        }
        if (scoped === "GET /v1/agents/languages") return jsonResponse(DEFAULT_AGENT_LANGUAGES);
        // THE WORKING ROSTER, answered "no agents" by default: the client shell reads it for
        // whether every agent helps customers (`useLeadNouns`), and none keeps the lead words
        // every existing assertion was written against. A test about agents names the route.
        if (scoped === "GET /v1/agents") return jsonResponse([]);
        // WHAT EACH AGENT HAS DONE, answered "no calls" by default: the agent page's header
        // reads it for "Calls (n)". A test about the count names the route.
        if (scoped === "GET /v1/agents/stats") return jsonResponse([]);
        // EACH AGENT'S DAY (W8.3), answered "no calls today" by default: the roster reads it
        // for its "Today:" line. A test about the line names the route.
        if (scoped === "GET /v1/analytics/agents-today") {
          return jsonResponse({ ist_date: "2026-11-28", timezone: "Asia/Kolkata", agents: [] });
        }
        // THE LAST HOUR AND THE WEEKLY SCORECARD (W8.2, W8.5), answered "nobody on a call" and
        // "no week read" by default, with no campaign or line to filter by: the Performance
        // screen reads all four. A test about one names its route.
        if (path.startsWith("/v1/analytics/last-hour")) {
          return jsonResponse({ live_now: 0, calls: 0, slots: [] });
        }
        if (path.startsWith("/v1/analytics/quality-weeks")) return jsonResponse({ weeks: [], gap_agents: [] });
        if (scoped === "GET /v1/campaigns") return jsonResponse([]);
        if (scoped === "GET /v1/inbound-lines") return jsonResponse([]);
        // TODAY'S TEST CALLS (D-885), answered "none today" by default: every trial card
        // reads them. A test about the card's calls names the route itself.
        if (scoped === "GET /v1/trial/calls") return jsonResponse([]);
        // THE TRIAL, answered "not on one" by default: the client sidebar reads it to choose
        // the short trial list, and the voice picker for its price line. A test about a
        // trial names the route itself.
        if (scoped === "GET /v1/trial") return jsonResponse(NOT_ON_TRIAL);
        // THE CREDIT LOTS AND THE PACK CARD, answered "no open credit" and "this role may
        // not read the card" by default: every voice picker prices its voices from them, and
        // with neither it says the price shows when credit is added. A test about a price
        // names the routes itself.
        if (scoped === "GET /v1/billing/wallet/lots") return jsonResponse(NO_OPEN_LOTS);
        if (scoped === "GET /v1/billing/topups/packs") {
          return new Response(JSON.stringify({ title: "Not allowed", status: 403, code: "forbidden" }), {
            status: 403,
            headers: { "content-type": "application/problem+json" },
          });
        }
        // THE PHONE SERVICE, answered "answering" by default: the client shell's banner and
        // every test-call button read it. A test about an outage names the route itself.
        if (scoped === "GET /v1/phone-service") return jsonResponse({ state: "answering", since: null });
        // The operations screen's engine-health panel, answered "answering" by default; a
        // test about an outage names the route itself.
        if (scoped === "GET /v1/ops/engine-health") return jsonResponse(ENGINE_ANSWERING);
        // WHERE A TEST CALL RINGS FROM (D-1020), answered "our test number" by default: every
        // test-call form reads it. A test about the account's own number names the route.
        if (scoped.startsWith("GET /v1/trial/rings-from?")) return jsonResponse({ own_number: null });
        // WHETHER A TYPED NUMBER WAS ATTESTED BEFORE, answered "no" by default: every test-call
        // form asks once a number is typed. A test about the pre-tick names the route itself.
        if (scoped === "POST /v1/trial/own-number") return jsonResponse({ attested: false });
        if (scoped === "POST /v1/trial/get-ready") return jsonResponse({ asked: false });
        // WHETHER A SIGNUP'S WEB ADDRESS IS FREE (W1.8), answered "free" by default: the signup
        // form asks once typing pauses. A test about a taken address names the route itself.
        if (scoped === "POST /v1/auth/signup/slug-availability") {
          const asked = JSON.parse(typeof init?.body === "string" ? init.body : "{}") as { slug?: string };
          return jsonResponse({ slug: asked.slug ?? "", available: true, reason: null, message: null, suggestion: null });
        }
        // THE PROMO CHECK AT PUT-LIVE (D-943), answered "clear" by default: every put-live
        // dialog reads it. A test about the warning names the route itself.
        // And the campaign's call type, answered "not said yet" (rendered as nothing).
        const purposeOf = /^GET \/v1\/compliance\/call-purpose\/campaigns\/([^/]+)$/.exec(scoped);
        if (purposeOf) {
          return jsonResponse({
            campaign_id: purposeOf[1],
            agent_id: "00000000-0000-7000-8000-000000000000",
            purpose: { purpose: "unclear", label: "Not said yet", basis: "none", window: null, explanation: "" },
            report: { verdict: "clear", blocks_launch: false, findings: [], truncated: false, fix: "" },
            blocks_launch: false,
          });
        }
        const promo = /^GET \/v1\/compliance\/promo-check\/agents\/([^/]+)$/.exec(scoped);
        if (promo) {
          return jsonResponse({
            agent_id: promo[1],
            places_calls: true,
            reading: "saved",
            report: { verdict: "clear", blocks_launch: false, findings: [], truncated: false, fix: "" },
          });
        }
        // A JOB'S SUGGESTED LEAD-DETAIL CHANGES (D-889, D-1029), answered "checked, none" by
        // default in both realms: every What it notes editor reads them. A test about the
        // suggestions names the route itself.
        if (
          /^GET \/v1\/(campaigns|inbound-lines)\/[^/]+\/lead-suggestions$/.test(scoped) ||
          /^GET \/v1\/admin\/tenants\/[^/]+\/(campaigns|inbound-lines)\/[^/]+\/lead-suggestions$/.test(scoped)
        ) {
          return jsonResponse(NO_LEAD_SUGGESTIONS);
        }
        // WHETHER AN AGENT'S CALLERS FOLLOW ALONG ON THEIR PHONE, answered "judged, neither"
        // by default: the Overview and Settings read it. A test about the suggestion names the
        // route itself.
        if (/^GET \/v1\/agents\/[^/]+\/caller-help$/.test(scoped)) {
          return jsonResponse(NO_CALLER_HELP);
        }
        // A WORK'S FIRST WORDS (W1.3), answered "nothing to hear yet" by default: Hear it and
        // every test-call fold read them, and with nothing playable they show nothing. A test
        // about hearing them names the route itself.
        if (/^GET \/v1\/agents\/[^/]+\/first-words\?/.test(scoped)) {
          return jsonResponse(NOTHING_TO_HEAR);
        }
        // THE CAMPAIGN LIMITS the console sets, answered with their defaults: every campaign
        // form reads them. A test about a raised limit names the route itself.
        if (scoped === "GET /v1/campaigns/limits") {
          return jsonResponse(DEFAULT_CAMPAIGN_LIMITS);
        }
        // THE CALL LOG'S RETENTION LINE and THE INBOUND DAY (W4.1, W12.9), answered with the
        // defaults and a quiet day: the call log, the lines list and every line page read
        // them. A test about either names the route itself.
        if (scoped === "GET /v1/calls/kept") {
          return jsonResponse({ recording_days: 90, transcript_days: 365 });
        }
        // A CALL'S TEAM NOTES (W7.2), answered "none yet" by default: every call page with a
        // person on file reads them. A test about notes names the route itself.
        if (/^GET \/v1\/calls\/[^/]+\/notes$/.test(scoped)) {
          return jsonResponse({ items: [], total: 0, limit: 50 });
        }
        if (scoped === "GET /v1/inbound-lines/today") {
          return jsonResponse({ day: "2026-11-28", lines: [] });
        }
        if (/^GET \/v1\/inbound-lines\/[^/]+\/missed-call-back$/.test(scoped)) {
          return jsonResponse({ state: "off", follow_up_id: null, covered_by: null, covered_by_name: null });
        }
        if (/^GET \/v1\/admin\/tenants\/[^/]+\/business-copy$/.test(scoped)) {
          return jsonResponse(NO_ADMIN_BUSINESS_COPY);
        }
        // BOTH SHELLS' LIVE CHANGE STREAM (D-774), held open and silent by default: every
        // `/admin` and `/c/<slug>` screen mounts it, and a stream that says nothing is what
        // a quiet account looks like. A test about live updates names the route itself.
        if (scoped === "GET /v1/live" || scoped === "GET /v1/admin/live") {
          return neverAnswers(init?.signal);
        }
        // A SCRIPT DRAFT'S LIVE STREAM, answered "not here" by default: the campaign and line
        // pages open it whenever Pip is writing or has written a draft, and without it they
        // show their own writing line and part-by-part review, which is what every existing
        // assertion was written against. A test about the live draft names the route itself.
        if (/^GET \/v1\/(campaigns|inbound-lines)\/[^/]+\/script-draft\/stream$/.test(scoped)) {
          return new Response(JSON.stringify({ title: "Not found", status: 404 }), {
            status: 404,
            headers: { "content-type": "application/problem+json" },
          });
        }
        recordUnanswered(scoped);
        throw new Error(
          `test stub has no route for ${scoped} — add it to the routes table, ` +
            `or the screen under test is calling an endpoint nobody expected`,
        );
      }
      // A route may answer as a FUNCTION OF THE REQUEST, which the leads screen made
      // necessary: its lens now travels in a POST body (hard rule 6 — the search term
      // matches a phone number), so `/v1/leads/search` is ONE path that has to answer
      // differently for "unfiltered" and "filtered to hot". A path-keyed table used to
      // tell those apart by the query string and no longer can. The function is given the
      // call it is answering, so a test says which lens it is answering rather than
      // relying on call ORDER, which is what a queue of responses would have meant.
      const route = routes[key];
      const answer = typeof route === "function" ? (route as RouteAnswer)(calls[calls.length - 1]) : route;
      // A route that builds its own `Response` — a streamed body (the live speaking
      // stream is server-sent events) has no JSON form. A function route should build a
      // fresh one per request, because a body can be read only once.
      if (answer instanceof Response) return answer;
      if (answer instanceof NeverAnswers) return neverAnswers(init?.signal);
      if (answer instanceof NoReply) throw new TypeError("Failed to fetch");
      if (answer instanceof NoContent) return new Response(null, { status: 204 });
      if (answer instanceof CsvResponse) {
        return new Response(answer.body, {
          status: 200,
          headers: { "content-type": "text/csv; charset=utf-8" },
        });
      }
      if (answer instanceof ProblemResponse) {
        return new Response(JSON.stringify(answer.body), {
          status: answer.status,
          headers: { "content-type": "application/problem+json", ...answer.headers },
        });
      }
      return jsonResponse(answer);
    }),
  );
  return calls;
}

/** `GET /v1/agents/languages` with nothing staged switched on and the platform default
 *  (Telugu) first, as the server answers. See `stubApi`. */
export const DEFAULT_AGENT_LANGUAGES = {
  languages: (
    [
      ["te-IN", ["en-IN"]],
      ["hi-IN", ["te-IN", "en-IN"]],
      ["en-IN", ["te-IN"]],
    ] as const
  ).map(([tag, extra]) => ({ tag, name: LANGUAGE_NAMES[tag], default_extra: [...extra] })),
  new_agent_language: "te-IN",
};

/** A live, fully authenticated session per realm. See the fallback in `stubApi`. */
const DEFAULT_SESSIONS: Record<string, unknown> = {
  "GET /v1/auth/admin/session": {
    realm: "admin",
    subject_id: "0192f0aa-0000-7000-8000-00000000000a",
    mfa_complete: true,
    email_verified: true,
    idle_timeout_seconds: 30 * 60,
    stay_signed_in: false,
  },
  "GET /v1/auth/client/session": {
    realm: "client",
    subject_id: "0192f0aa-0000-7000-8000-0000000000c1",
    mfa_complete: true,
    email_verified: true,
    idle_timeout_seconds: 12 * 60 * 60,
    stay_signed_in: false,
  },
  // The public header's signed-in question, answered like the restore above.
  "GET /v1/auth/client/session/status": { signed_in: true },
  // D-703: which sign-in doors are open. Signup open, Google off, unless a test says so.
  "GET /v1/auth/client/sign-in-options": { google: false, self_serve_signup: true },
};

/** `GET /v1/trial` for an account that is not on a free trial. See `stubApi`. */
export const NOT_ON_TRIAL = {
  on_trial: false,
  minutes_used: 0,
  calls_today: 0,
  daily_cap: 0,
  can_call: false,
  max_call_seconds: 0,
  needs_number: false,
  paid_test_calls: false,
  pledge_accepted: false,
  shared_line: false,
};

/** `GET /v1/billing/wallet/lots` for a wallet with no open credit. See `stubApi`. */
export const NO_OPEN_LOTS = { lots: [], tiers: [], overdraft_inr: "0.0000" };

/** An agent's suggestions once a pass found nothing to change. See `stubApi`. */
export const NO_LEAD_SUGGESTIONS = { state: "done", suggestions: [], checked_at: null };

const NOT_SUGGESTED = { suggested: false, reason: "", on: false, dismissed: false, ask: false };
/** An agent judged to need neither caller-help setting. See `stubApi`. */
export const NO_CALLER_HELP = {
  state: "done",
  screen_guide: NOT_SUGGESTED,
  give_time: NOT_SUGGESTED,
  checked_at: null,
};

/** A work's first words before its script is written (W1.3). See `stubApi`. */
export const NOTHING_TO_HEAR = {
  text: null,
  language: "te-IN",
  playable: false,
  unavailable_rule: "first_words_not_written",
  unavailable_reason: "It has nothing to say yet. Its script is still being written.",
  parts: [],
};

/** `GET /v1/lead-stages` for a business that has named no stage. */
export const PLATFORM_LEAD_STAGES = {
  stages: (["new", "contacted", "interested", "hot", "won", "lost"] as const).map((key) => {
    const label = key === "hot" ? "Goal reached" : key.charAt(0).toUpperCase() + key.slice(1);
    return { key, label, default_label: label, named: false };
  }),
};

/** `GET /v1/business-copy` before the first copy lands. See the fallback in `stubApi`. */
export const NO_BUSINESS_COPY = {
  placeholders: null,
  steps: [],
  caller_details: [],
  example_questions: [],
  // The unknown profile: every capability not yet judged.
  capabilities: Object.fromEntries(
    ["takes_bookings", "takes_orders", "quotes_prices", "has_premises", "sells", "health_business"].map(
      (key) => [key, { reason: "", applies: null }],
    ),
  ) as Record<
    "takes_bookings" | "takes_orders" | "quotes_prices" | "has_premises" | "sells" | "health_business",
    { reason: string; applies: boolean | null }
  >,
  objections: [],
  caller_noun: null,
  pip_questions: [],
  language: null,
  generated_at: null,
  refreshing: false,
  stop_reason: null,
  stop_message: null,
};

/** The operator's read of the same, on a client's page. */
export const NO_ADMIN_BUSINESS_COPY = {
  ...NO_BUSINESS_COPY,
  model: null,
  cost_inr: null,
  absorbed: false,
  last_trigger: null,
  last_attempt_at: null,
};

function jsonResponse(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "content-type": "application/json" },
  });
}

export interface ClientPageRender extends RenderResult {
  /** Every request the screen made, in order — the seam hard rule 6 is asserted at. */
  calls: ApiCall[];
}

/**
 * Async because these screens SUSPEND on the first paint.
 *
 * `ClientRealmProvider` puts a Suspense boundary around `useSearchParams`, and a route
 * page reads its `params` promise with React 19's `use()`. A plain synchronous `render`
 * therefore returns with the fallback on screen and React's own resumption happening
 * outside `act` — which shows up as an empty container and a warning, not as a failure
 * anyone can read. Awaiting an async `act` lets the boundary resolve before the test
 * looks.
 *
 * `sharedClient` exists for ONE kind of claim and should not be reached for otherwise: a
 * defect that only appears when a second mount reads the FIRST mount's cache. The app has
 * exactly one `QueryClient` per shell mount (`app/providers.tsx`), so navigating between
 * two screens keeps it while a fresh `renderClientPage` does not — which means a test
 * that remounts with its own client cannot fail on a cache-survival bug at all, and would
 * be a guard that reads like one without being one. Every other test wants the default:
 * an isolated client is what keeps suites from leaking state into each other.
 */
export async function renderClientPage(
  ui: ReactElement,
  routes: Routes,
  slug = "acme",
  sharedClient?: QueryClient,
): Promise<ClientPageRender> {
  const calls = stubApi(routes);
  const client =
    sharedClient ??
    new QueryClient({
      // No retries: every route here answers 200 or throws, so a retry can only turn a
      // broken premise into a slow one.
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
  let result!: RenderResult;
  await act(async () => {
    result = render(
      <QueryClientProvider client={client}>
        <ClientRealmProvider slug={slug}>
          <PaperworkProvider>{ui}</PaperworkProvider>
        </ClientRealmProvider>
      </QueryClientProvider>,
    );
  });
  return Object.assign(result, { calls });
}

/**
 * Render an `/admin` screen — no realm provider, because the admin realm has none.
 *
 * `lib/api/admin.ts` builds its own `adminSession()` per call rather than reading a
 * context, which is the separation CLAUDE.md requires between the two realms ("separate
 * route groups + separate Clerk apps — never share session logic"). Wrapping an admin
 * page in `ClientRealmProvider` would test a composition the app does not have, and
 * would quietly give the page an org slug it is never supposed to hold: these are
 * CROSS-tenant reads.
 *
 * Not async, unlike `renderClientPage`: there is no Suspense boundary here and no
 * `use(params)` promise on the screens this renders. `findBy*` still awaits the query.
 */
export function renderAdminPage(ui: ReactElement, routes: Routes): ClientPageRender {
  const calls = stubApi(routes);
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const result = render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
  return Object.assign(result, { calls });
}

/**
 * Assert a sentence appears EXACTLY once on screen.
 *
 * `getByText` already throws on a second match, but it throws with "found multiple
 * elements", which reads as a selector problem. Several assertions in this suite are
 * about duplication itself — a reviewer's note that must not be printed twice — so the
 * count is the subject and says so.
 */
export function expectTextCount(container: HTMLElement, needle: string, times: number): void {
  const matches = (container.textContent ?? "").split(needle).length - 1;
  expect(matches, `occurrences of ${JSON.stringify(needle)}`).toBe(times);
}
