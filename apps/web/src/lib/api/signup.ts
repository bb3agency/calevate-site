"use client";

/**
 * Self-serve signup (D-34 motion 2, FLOWS §2 route 1).
 *
 * `POST /v1/auth/signup` is NOT an unauthenticated route, and that shapes this module.
 * The caller holds a client-realm session and has no organization YET — the state the
 * invitation-accept route handles — so the request carries a client-realm token and no
 * org: the membership is what the call creates. `/v1/auth/` sits on the API's public
 * prefixes because no permission can gate a caller with no organization, which is a
 * statement about permissions, not about identity.
 *
 * Two failure modes are first-class rather than incidental, because both are the
 * normal state of the world rather than a bug:
 *
 *  - `signup_disabled` — the R-11 kill switch, which DEFAULTS OFF. Most deployments
 *    will refuse every signup, and a form that answers that with a red "something went
 *    wrong" would send a business to support to report an outage that isn't one.
 *  - `signup_load_shed` — the platform is in reduced/emergency/maintenance mode and is
 *    not creating accounts. Transient; "try again shortly" is the honest answer.
 *
 * There is no way to ASK the API whether signup is open before submitting — there is no
 * probe endpoint, and `POST /v1/auth/signup` is the only thing that knows. Until there
 * is one, the deployment's own build-time answer stands in; see `SIGNUP_OPEN` in `lib/signupConfig.ts`.
 */

import { useMutation, useQuery, type UseQueryResult } from "@tanstack/react-query";

import { clientRealmSession } from "@/lib/authn/realmSessions";

import { ApiProblem, apiRequest, type Session } from "./client";
import type { components } from "./schema";

type Schemas = components["schemas"];

export type SignupIn = Schemas["SignupIn"];
export type SignupOut = Schemas["SignupOut"];

/**
 * The signup caller's session: a client-realm identity with an EMPTY org slug.
 *
 * Not a bug and not a placeholder — `current_identity` resolves the user from the
 * token alone and never looks at `X-Org-Slug`, precisely because this caller has no
 * organization to name. Passing a slug here would be inventing a tenant the caller is
 * not a member of.
 */
export function signupSession(): Session {
  return clientRealmSession("");
}

/** Mirrors `admin_service.slugify` closely enough to PREVIEW the URL. The server
 * derives, validates, reserves and de-collides the real one — and the slug is
 * immutable once set, so this is a preview and never an authority.
 *
 * Truncation comes BEFORE the hyphen strip, as it does server-side, so a long name cut
 * at 40 characters never previews a trailing hyphen the server would not produce.
 *
 * **The empty string is a real answer**: a name typed in Telugu or Devanagari script has no character in
 * `[a-z0-9]`, so such a business derives nothing at all. The
 * server refuses that with `slug_not_derivable` rather than inventing a URL; callers of
 * this function must therefore treat "" as "ask the person", never as "let it through"
 * — see `slugIsDerivable`. */
export function previewSlug(name: string): string {
  return name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .slice(0, 40)
    .replace(/^-|-$/g, "");
}

/** Would the server accept this as a derived slug, or must the person type one?
 *
 * The 3-character floor is `admin_service.SLUG_RE`'s, and it is why a two-letter
 * business name ("Om") is refused as loudly as a Telugu one. Named rather than inlined
 * because both signup surfaces ask it and a form that submits what the server will
 * refuse is the failure `SIGNUP_OPEN` (`lib/signupConfig.ts`) exists to avoid. */
export function slugIsDerivable(name: string): boolean {
  return previewSlug(name).length >= 3;
}

/** Is this refusal the kill switch, rather than something the business did wrong? */
export function isSignupClosed(error: unknown): error is ApiProblem {
  return error instanceof ApiProblem && error.code === "signup_disabled";
}

/** Is this refusal load-shedding — the same "not now" with a different lifetime? */
export function isSignupDeferred(error: unknown): error is ApiProblem {
  return error instanceof ApiProblem && error.code === "signup_load_shed";
}

/**
 * Is this refusal "confirm your email address first"?
 *
 * A THIRD first-class refusal, for the same reason as the other two: it is a normal step
 * rather than a fault. `POST /v1/auth/signup` requires `users.email_verified_at`
 * (`apps/api/tenancy/signup.py::assert_email_verified`), and D-185 deliberately does NOT
 * set it when an invitation is redeemed — possession of a forwarded link is not proof of
 * the mailbox — so a brand-new account arrives here unverified as the ORDINARY case.
 *
 * Rendered as a red "something went wrong" it would be the worst kind of dead end: the
 * person has done nothing wrong, the fix takes thirty seconds, and the door
 * (`/auth/account`, D-174) already exists. So the page sends them there and back.
 */
export function isSignupUnverified(error: unknown): error is ApiProblem {
  return error instanceof ApiProblem && error.code === "email_not_verified";
}

export type SlugAvailability = Schemas["SlugAvailabilityOut"];

/** The server's own shape rule (`admin_service.SLUG_RE`): only such an address is worth asking about. */
export const SLUG_SHAPE = /^[a-z0-9-]{3,40}$/;

/**
 * Whether a web address is free, asked as it is typed (W1.8), so a taken one is said, with a
 * free one like it, before Create is pressed. The address goes in the BODY, never the URL, as
 * the signup does. A free answer is not a hold: the signup checks again.
 */
export function useSlugAvailability(slug: string, enabled: boolean): UseQueryResult<SlugAvailability> {
  return useQuery({
    queryKey: ["signup", "slug-availability", slug] as const,
    queryFn: () =>
      apiRequest<SlugAvailability>(signupSession(), "/v1/auth/signup/slug-availability", {
        method: "POST",
        body: { slug },
      }),
    enabled: enabled && SLUG_SHAPE.test(slug),
    staleTime: 30_000,
    retry: false,
  });
}

export function useSignup() {
  return useMutation({
    mutationFn: (payload: SignupIn) =>
      apiRequest<SignupOut>(signupSession(), "/v1/auth/signup", {
        method: "POST",
        body: payload,
      }),
  });
}

export type SignupTerms = Schemas["SignupTermsOut"];

export const SIGNUP_TERMS_PATH = "/v1/public/signup-terms";
export const SIGNUP_TERMS_QUERY_KEY = ["public", "signup-terms"] as const;

/**
 * The agreements and the no-cold-calls pledge the form's two ticks accept, at the versions
 * the signup must echo. Read as nobody: the route reads nothing about its caller.
 */
export function useSignupTerms(): UseQueryResult<SignupTerms> {
  return useQuery({
    queryKey: SIGNUP_TERMS_QUERY_KEY,
    queryFn: () => apiRequest<SignupTerms>({ orgSlug: "" }, SIGNUP_TERMS_PATH),
    staleTime: Infinity,
  });
}

/** The refusals that mean a document or the pledge changed while the form was open. */
const STALE_TERMS_CODES: ReadonlySet<string> = new Set([
  "legal_version_not_current",
  "legal_statement_not_current",
  "outbound_pledge_version_stale",
]);

/** Did the signup fail because what the form showed is no longer current? Then the form
 * reads the texts again and asks for the ticks again. */
export function isSignupTermsStale(error: unknown): error is ApiProblem {
  return error instanceof ApiProblem && STALE_TERMS_CODES.has(error.code);
}

/** What the two ticks put in the request: the server's own versions, echoed. */
export function signupTermsPayload(terms: SignupTerms): Pick<SignupIn, "agreements" | "pledge"> {
  return {
    agreements: {
      documents: terms.documents.map((doc) => ({ slug: doc.slug, version: doc.version })),
      statement_version: terms.acceptance_statement_version,
    },
    pledge: { version: terms.pledge_version, text_sha256: terms.pledge_text_sha256 },
  };
}
