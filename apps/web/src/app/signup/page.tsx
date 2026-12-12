"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ArrowRight, Check, CircleAlert, Mail, ShieldCheck } from "lucide-react";

import { Providers } from "@/app/providers";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { FIELD_FLUSH, Field } from "@/components/arc/field";
import {
  Card,
  FIELD,
  NoticeBox,
  PRIMARY_BUTTON,
  ProblemNotice,
  SECONDARY_BUTTON,
  Skeleton,
} from "@/components/ui";
import { AuthCard, AuthHeading, AuthPageFrame } from "@/components/authPage";
import { AuthShowcase } from "@/components/authn/authShowcase";
import { CreateAccountForm } from "@/components/authn/createAccountForm";
import { useSignInOptions } from "@/components/authn/googleSignIn";
import { useFormValidation } from "@/components/formValidation";
import { ApiProblem } from "@/lib/api/client";
import { CLIENT_ACCOUNT_PATH, CLIENT_SIGN_IN_PATH } from "@/lib/authn/clientAuthn";
import { ClientSessionProvider, useClientSession } from "@/lib/authn/clientSession";
import { lookup } from "@/lib/lookup";
import { SIGNUP_CONTACT_EMAIL } from "@/lib/signupConfig";
import { useBusinessTypes } from "@/lib/businessTypes";
import {
  isSignupClosed,
  isSignupDeferred,
  isSignupTermsStale,
  isSignupUnverified,
  previewSlug,
  signupTermsPayload,
  slugIsDerivable,
  useSignup,
  useSignupTerms,
  useSlugAvailability,
} from "@/lib/api/signup";

import { AGREEMENTS_TICK, PLEDGE_TICK, SignupTicks } from "./SignupTicks";

/**
 * Self-serve signup — `app.whybvoice.com/signup` (D-34 motion 2, FLOWS §2; D-703).
 *
 * Two steps, because the identity and the workspace are two things (D-37): a WHYB Voice
 * account first (`CreateAccountForm`: Google, or an email code and a password), then the
 * business (`SignupForm` → `POST /v1/auth/signup`, which starts the free trial).
 *
 * Whether signing up is open is the SERVER's live answer (`GET /v1/auth/client/sign-in-
 * options`, the `self_serve_signup_enabled` console switch), so a closed deployment says
 * so before any form, and an operator can open or close it without a deploy. The refusal
 * paths stay wired under the form, because the server stays the authority.
 *
 * The agreements and the no-cold-calls pledge are asked here, once, as two ticks (D-855), and
 * recorded with the account by the same request: the new owner's first test call then needs
 * neither. A document or pledge that changed while the form was open is refused by the server;
 * the form reads the texts again and asks for the ticks again.
 *
 * What a new account can and cannot do is the server's sentence: `next_steps` comes back
 * on the response and the success panel renders only what arrived.
 *
 * No app shell wraps this route, so it carries its own frame and scroll container.
 */

/**
 * The wire name of every field this form owns, and the DOM id its input carries.
 *
 * Exists so a server-side field error can be put NEXT TO the input it is about and
 * announced as that input's description, rather than only in a list at the top of the
 * page. A validation message a screen-reader user meets while tabbing is the difference
 * between fixing an answer and re-reading the whole form.
 *
 * Read with `lookup` and never `TABLE[name]`: `field` is a string the SERVER chose, and
 * a wire value of `constructor` resolves to the `Object` function on a plain index —
 * which is truthy, so the "we do not own this field" branch would never fire and the
 * message would be dropped from the summary instead (src/lib/lookup.ts).
 */
const FIELD_IDS = {
  business_name: "signup-business-name",
  slug: "signup-slug",
  vertical_template: "signup-vertical",
  billing_email: "signup-billing-email",
  partner_code: "signup-partner-code",
} satisfies Record<string, string>;

type ProblemField = NonNullable<ApiProblem["fields"]>[number];

/** The server's message for one field, or nothing. A `find` rather than a table read —
 * the key here is OUR literal, so there is no dynamic index to make safe. */
function fieldMessage(fields: ProblemField[], name: string): string | undefined {
  return fields.find((f) => f.field === name)?.message;
}

/** Fields shown beside a control of their own rather than only in the summary. */
const OWNED_ELSEWHERE: ReadonlySet<string> = new Set([AGREEMENTS_TICK, PLEDGE_TICK]);

export default function SignupPage() {
  return (
    // The CLIENT realm's session provider, mounted here because this route is outside
    // the `/c/<slug>` shell that mounts it for the console. The PROVIDER and not the
    // GATE: a stranger with no session belongs on this page, reading the panel that says
    // what they need — `ClientSessionGate` would replace the whole screen with a
    // sign-in prompt, which is the demand-with-no-context this page exists to avoid.
    <ClientSessionProvider>
      <Providers>
        <AuthPageFrame realmLabel="Create your account" aside={<AuthShowcase />} width="wide">
            {/* The kill switch is checked FIRST, above both the form and the account
                gate: on a deployment that opens no workspaces, sending a stranger off to
                create an account would be walking them one screen further into a door
                that is shut. The gate sits above the form component for the same
                shape of reason — a closed deployment does not mount the form at all, so
                no state and no mutation hook exist to reach an endpoint certain to
                refuse them. */}
            <SignupGate />
        </AuthPageFrame>
      </Providers>
    </ClientSessionProvider>
  );
}

/** Open or closed, as the server says right now; a skeleton until it has said. */
function SignupGate() {
  const options = useSignInOptions();
  if (options.isPending) return <Skeleton rows={4} label="Loading…" />;
  // A failed read is not a "closed" answer: telling a visitor signup is shut because the
  // API blinked turns them away from a door that is open.
  if (options.data === undefined) {
    return (
      <AuthCard>
        <AuthHeading title="We could not open signup" />
        <ProblemNotice error={options.error} onRetry={() => void options.refetch()} />
      </AuthCard>
    );
  }
  if (!options.data.self_serve_signup) return <SignupClosed deferred={false} />;
  return <SignupOrAccount />;
}

/**
 * The business form for somebody signed in, account creation for somebody who is not.
 * Read off the RESTORED session row (the server's answer to `GET /v1/auth/client/
 * session`), so a stale cookie renders account creation rather than a form that 401s.
 */
function SignupOrAccount() {
  const { status, session } = useClientSession();
  // While the restore is in flight `session` is null for a signed-in owner too; deciding
  // then drew the create-account form for them and swapped it for the workspace form a
  // moment later, under whatever they had started typing.
  if (status === "restoring") return <Skeleton rows={4} label="Loading…" />;
  return session !== null ? (
    <SignupForm />
  ) : (
    <AuthCard>
      <CreateAccountForm onCreated={() => window.location.reload()} />
      <p className="mt-6 text-center text-body text-ink-muted">
        Already have an account?{" "}
        <Link
          href={CLIENT_SIGN_IN_PATH}
          className="font-medium text-brand-strong underline underline-offset-2 dark:text-brand-bright"
        >
          Sign in
        </Link>
      </p>
    </AuthCard>
  );
}

/**
 * The closed door, said once — reached two ways and identical from both.
 *
 * `deferred` splits the two closures because they have different lifetimes and so
 * different instructions: the kill switch will not clear by waiting (talk to us),
 * load-shedding will (try again shortly). Collapsing them would either tell a business
 * to wait for something that is never going to happen on its own, or send someone to
 * support over a five-minute reduced-mode window.
 *
 * There is deliberately NO form here and no disabled submit button: a control whose only
 * possible outcome is a refusal is not an affordance, it is a trap. What replaces it is
 * the route that does work — a human at WHYB Voice opening the account by hand, which is
 * how every account is opened today anyway.
 *
 * HONESTY FIX carried in with the design pass: this panel used to end "usually the same
 * day". Nothing measures that — there is no ops SLA for account setup anywhere in the
 * docs — so it was a turnaround promise made by a screen with no way to keep it. Removed
 * rather than restyled.
 */
function SignupClosed({
  deferred,
  remediation,
  onRetry,
}: {
  deferred: boolean;
  remediation?: string;
  onRetry?: () => void;
}) {
  return (
    <AuthCard>
      <AuthHeading title={deferred ? "Not right now" : "Signing up online is closed"} />
        <div className="space-y-3 text-body text-ink-muted">
          <p>
            {deferred
              ? "New accounts are paused. Nothing you entered was wrong."
              : "Every business is set up by hand with you."}
          </p>
          {/* The server's sentence wins when there is one; it knows why THIS request was
              refused. The fallback is only for the build-time closure, where no request
              was made and so no server has spoken. */}
          <p>
            {remediation ??
              (deferred
                ? "Give it a few minutes and try again."
                : "Talk to us and we will set your business up with you.")}
          </p>
          {!deferred && SIGNUP_CONTACT_EMAIL && (
            <p className="flex items-start gap-1.5">
              <Mail aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-ink-faint" />
              <span>
                Write to{" "}
                <a
                  className="font-medium text-brand-strong underline underline-offset-2 dark:text-brand-bright"
                  href={`mailto:${SIGNUP_CONTACT_EMAIL}`}
                >
                  {SIGNUP_CONTACT_EMAIL}
                </a>
                , or reply to whoever showed you the demo.
              </span>
            </p>
          )}
          {!deferred && (
            /* A button, not a path to type (e2e audit OB-21): sign-in opens the account. */
            <p className="flex flex-wrap items-center gap-x-3 gap-y-2 text-meta text-ink-muted">
              <span>Already have an account?</span>
              <Link href={CLIENT_SIGN_IN_PATH} className={SECONDARY_BUTTON}>
                Sign in
              </Link>
            </p>
          )}
          {onRetry && (
            <button type="button" onClick={onRetry} className={SECONDARY_BUTTON}>
              Try again
            </button>
          )}
        </div>
    </AuthCard>
  );
}

/**
 * "Confirm your email address first" — a step, rendered as a step.
 *
 * The account exists and the session is valid; what is missing is proof of the mailbox,
 * which `/auth/account` takes a code to establish (D-174). The two things this panel is
 * careful about are the two that would make it a dead end:
 *
 * **It links to the door.** `SignupClosed`'s sibling panel deliberately does not link
 * anywhere, because the thing it describes cannot be cleared by the person reading it.
 * This one can be, in under a minute, so not linking would be the failure the stranger's
 * panel above exists to avoid — sent one screen further with nothing to press.
 *
 * **It keeps the retry.** Coming back is the second half of the loop, and a person who
 * has just verified in another tab should not have to retype five fields —
 * `signup.reset()` clears the error and re-renders the form with its state intact,
 * because the form's state lives in `SignupForm` and this panel is rendered by it.
 */
function ConfirmYourAddress({
  remediation,
  onRetry,
}: {
  remediation?: string;
  onRetry: () => void;
}) {
  return (
    <AuthCard>
      <AuthHeading title="Confirm your email address first" />
        <div className="space-y-3 text-body text-ink-muted">
          <p>
            It takes one emailed code.
          </p>
          {/* The server's sentence when it gave one — it knows why THIS request was
              refused. The fallback covers only the shape where none arrived. */}
          <p>{remediation ?? "Open your account settings and confirm your address."}</p>
          <div className="flex flex-wrap gap-2">
            <Link href={CLIENT_ACCOUNT_PATH} className={PRIMARY_BUTTON}>
              Confirm my address
              <ArrowRight aria-hidden className="h-4 w-4" />
            </Link>
            <button type="button" onClick={onRetry} className={SECONDARY_BUTTON}>
              I have done that
            </button>
          </div>
        </div>
    </AuthCard>
  );
}

/** How long typing pauses before the address is checked. */
const SLUG_CHECK_PAUSE_MS = 400;

/** `value` once it has stopped changing for `ms`. */
function useSettled(value: string, ms: number): string {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), ms);
    return () => window.clearTimeout(timer);
  }, [value, ms]);
  return settled;
}

/** "Free", beside an address the server says nobody holds. */
function SlugFree({ shown }: { shown: boolean }) {
  if (!shown) return null;
  return (
    <span
      role="status"
      className="inline-flex items-center gap-1 text-meta font-medium text-brand-strong dark:text-brand-bright"
    >
      <Check aria-hidden className="h-3.5 w-3.5" strokeWidth={2.5} />
      Free
    </span>
  );
}

function SignupForm() {
  const signup = useSignup();
  // Every refusal is drawn on this page (beside its field, or as the panel that replaces
  // the form), so none is toasted.
  const signupFeedback = useActionFeedback(signup, { errorDisplay: "inline" });
  const [businessName, setBusinessName] = useState("");
  const valid = useFormValidation();
  const [slug, setSlug] = useState("");
  // No default (founder, REDESIGN-2): the trade shapes every agent, script and lead column
  // this business gets, so it is a choice the person makes, never one we make for them.
  const [vertical, setVertical] = useState<string>("");
  const businessTypes = useBusinessTypes();
  const [email, setEmail] = useState("");
  // A partner's link carries its code as `?partner=` (D-1055, `lib/api/partners.ts`). Read
  // once after mount rather than through `useSearchParams`, which would need a Suspense
  // boundary around the whole form; the field stays editable either way.
  const [partnerCode, setPartnerCode] = useState("");
  useEffect(() => {
    const fromLink = new URLSearchParams(window.location.search).get("partner");
    if (fromLink) setPartnerCode(fromLink.slice(0, 24));
  }, []);

  const derived = slug || previewSlug(businessName);
  // The server REFUSES to invent a URL for a name it cannot fold to ASCII
  // (`slug_not_derivable`), which on a Telugu-first product is the ordinary case rather
  // than an edge one. Asking here, before the POST, rather than letting the refusal come
  // back: a form that cannot succeed is a worse answer than a form that says what it
  // needs.
  const mustChooseSlug = businessName.trim().length > 0 && !slugIsDerivable(derived);
  const [editingSlug, setEditingSlug] = useState(false);
  const created = signup.data;
  const terms = useSignupTerms();
  const [agreed, setAgreed] = useState(false);
  const [pledged, setPledged] = useState(false);
  // What the form showed is no longer current: read it again and ask for both ticks again,
  // so nothing is recorded against words the person did not see.
  const stale = isSignupTermsStale(signup.error);
  const refetchTerms = terms.refetch;
  useEffect(() => {
    if (!stale) return;
    setAgreed(false);
    setPledged(false);
    void refetchTerms();
  }, [stale, refetchTerms]);

  // THE ADDRESS IS CHECKED AS IT IS TYPED (W1.8): a taken one is said before Create, with a
  // free one like it. Asked once the typing pauses, of the address that would be sent.
  const candidate = slug.trim() || derived;
  const settled = useSettled(candidate, SLUG_CHECK_PAUSE_MS);
  const availability = useSlugAvailability(settled, settled === candidate && candidate !== "");
  const answer = availability.data?.slug === candidate ? availability.data : undefined;
  const refused = answer && !answer.available ? answer : null;
  // The address WE derived is taken: the free one like it is filled in, and said. One the
  // person typed is theirs to change, so it is offered with a button instead.
  const [replaced, setReplaced] = useState<string | null>(null);
  useEffect(() => {
    if (refused?.reason === "taken" && refused.suggestion && slug.trim() === "") {
      setReplaced(refused.slug);
      setSlug(refused.suggestion);
    }
  }, [refused, slug]);

  // THE ONLY SOURCE OF A SUCCESS SCREEN. `signup.data` is set by TanStack Query only
  // after a 2xx that parsed, so there is no state this component can enter where it
  // reports an account without having been handed one.
  if (created) {
    return (
      <div className="space-y-5">
        <div>
          <span className="flex h-11 w-11 items-center justify-center rounded-full bg-brand-soft text-brand-strong">
            <ShieldCheck aria-hidden className="h-5 w-5" />
          </span>
          <h1 className="mt-3 text-2xl font-semibold tracking-tight text-ink [overflow-wrap:anywhere]">
            {created.name} is set up
          </h1>
          <p className="mt-2 text-body text-ink-muted">
            Your business is at{" "}
            {/* A slug runs to 40 monospace characters, wider than a 360px card; without a
                break point it pushes the page sideways. */}
            <code className="rounded bg-black/5 px-1 font-mono text-ink [overflow-wrap:anywhere] dark:bg-white/10">
              /c/{created.slug}
            </code>. You are its {created.role}.
          </p>
        </div>

        <Card title="What happens next">
          {/* The server's list, not ours: a second copy of these rules in the frontend
              would be a second copy to keep in step. */}
          <ul className="space-y-2">
            {created.next_steps.map((step) => (
              <li key={step} className="flex gap-2.5 text-body text-ink-muted">
                <CircleAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-brand" />
                <span>{step}</span>
              </li>
            ))}
          </ul>
          <p className="mt-3 text-meta text-ink-faint">
            Nothing is charged during your free trial.
          </p>
        </Card>

        <Link href={`/c/${created.slug}/agents/first`} className={PRIMARY_BUTTON}>
          Meet your agent
          <ArrowRight aria-hidden className="h-4 w-4" />
        </Link>
      </div>
    );
  }

  // Not a form problem either, and not a refusal: a STEP the person has not done yet.
  // `assert_email_verified` requires a proved mailbox before a workspace is created, and
  // an account redeemed from an invitation is unverified by design (D-185) — so this is
  // the ordinary path for a brand-new account, not an edge case. It replaces the form
  // for the same reason the two below do: nothing they type here can clear it.
  if (isSignupUnverified(signup.error)) {
    return <ConfirmYourAddress remediation={signup.error.remediation} onRetry={() => signup.reset()} />;
  }

  // The kill switch and the load-shed refusal are not errors the caller can fix by
  // correcting the form, so they replace it rather than sitting above it.
  if (isSignupClosed(signup.error) || isSignupDeferred(signup.error)) {
    const deferred = isSignupDeferred(signup.error);
    return (
      <SignupClosed
        deferred={deferred}
        // The server's own sentence when it gave one — it knows why it refused this
        // request and we do not.
        remediation={signup.error.remediation}
        onRetry={deferred ? () => signup.reset() : undefined}
      />
    );
  }

  const problem = signup.error instanceof ApiProblem ? signup.error : null;
  const fields = problem?.fields ?? [];
  const takenWords = refused
    ? refused.reason === "taken"
      ? refused.suggestion
        ? `Taken. Try ${refused.suggestion}.`
        : "Taken. Choose another web address."
      : (refused.message ?? "Choose another web address.")
    : undefined;
  const slugError = valid.message("slug") ?? takenWords ?? fieldMessage(fields, "slug");
  const showSlug =
    mustChooseSlug || editingSlug || (slug !== "" && replaced === null) || slugError !== undefined;
  /**
   * Field messages are shown AT their field, so the summary must not repeat them — but a
   * message about a field this form does not render would then vanish entirely, and a
   * dropped refusal is the one outcome worse than a duplicated one. Anything unowned goes
   * into the summary instead.
   */
  const unowned = fields.filter(
    (f) => lookup(FIELD_IDS, f.field) === undefined && !OWNED_ELSEWHERE.has(f.field),
  );

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-ink">
          Create your WHYB Voice workspace
        </h1>
        <p className="mt-2 text-body text-ink-muted">
          You will be its owner.
        </p>
      </div>

      {/*
       * Two error surfaces, split by WHERE the answer is, not by taste.
       *
       * A problem with no field list is about the request as a whole — `ProblemNotice` is
       * the repo's one way to render that, and it carries `remediation`, `retryable` and
       * the trace ref support will ask for. A problem WITH a field list is about specific
       * answers, and the accessible place for those is beside the inputs (`aria-invalid`
       * + `aria-describedby` below), so the summary here only points at them.
       */}
      {stale ? (
        <NoticeBox tone="stop" title="The agreements have just changed">
          <p role="alert" className="mt-1">
            Read them again below and tick both boxes.
          </p>
        </NoticeBox>
      ) : (
        problem && fields.length === 0 && <ProblemNotice error={signup.error} />
      )}
      {problem && fields.length > 0 && (
        <NoticeBox
          tone="stop"
          title={problem.message}
        >
          <div role="alert" className="mt-1 space-y-1">
            <p>Check the answers marked below.</p>
            {problem.remediation && <p>{problem.remediation}</p>}
            {unowned.length > 0 && (
              <ul className="list-inside list-disc">
                {unowned.map((f) => (
                  <li key={f.field}>{f.message}</li>
                ))}
              </ul>
            )}
            {/* NO TRACE REFERENCE ON THIS BRANCH. This arm is reached only when the
                server named specific answers to change, which is a refusal the person
                can clear themselves — and a 32-character id printed beside "check the
                answers marked below" competes with the only line that helps, and makes a
                fixable form look like an outage. `ProblemNotice` (the branch above, for a
                refusal that names nothing to fix) applies the same rule and still carries
                the reference where it is genuinely ours to look up. */}
          </div>
        </NoticeBox>
      )}

      <Card>
        <form
          className="space-y-5"
          noValidate
          onSubmit={valid.onSubmit(() => {
            // A taken address is never sent: the field already says so, and what to try.
            if (refused) {
              setEditingSlug(true);
              return;
            }
            // No account without both ticks; the server refuses one without them too.
            if (!terms.data || !agreed || !pledged) return;
            // Everything a prospect typed travels in the POST body. Nothing is ever put
            // in the path or a query string — hard rule 6: a URL lands in access logs,
            // proxy logs and the Referer header of the next request.
            signup.mutate({
              business_name: businessName,
              // Sent only when typed. Absent means the SERVER derives it — the same
              // `slugify` this form previews with, but with the reserved-word and
              // collision checks that only it can do.
              ...(slug.trim() ? { slug: slug.trim() } : {}),
              vertical_template: vertical,
              plan_tier: "self_serve",
              ...(email.trim() ? { billing_email: email.trim() } : {}),
              ...(partnerCode.trim() ? { partner_code: partnerCode.trim() } : {}),
              ...signupTermsPayload(terms.data),
            });
          })}
        >
          <Field
            id={FIELD_IDS.business_name}
            label="Business name"
            hint="What your callers know you as."
            /* OURS FIRST, then the server's. They are two answers to one question and
               only one can be shown; the client's is about what is on screen right now,
               while the server's arrived before the last keystroke. */
            error={valid.message("business_name") ?? fieldMessage(fields, "business_name")}
          >
            {(props) => (
              <input
                {...props}
                {...valid.track("business_name", "Enter your business name.")}
                required
                minLength={2}
                maxLength={120}
                autoComplete="organization"
                autoCapitalize="words"
                enterKeyHint="next"
                value={businessName}
                onChange={(e) => {
                  setBusinessName(e.target.value);
                  // The free address filled in was for the old name.
                  if (replaced !== null) {
                    setReplaced(null);
                    setSlug("");
                  }
                }}
                placeholder="Your business name"
                className={FIELD}
              />
            )}
          </Field>

          {/* THE WEB ADDRESS IS OURS TO DERIVE (e2e audit OB-22): a permanent, technical
              field at the first touch was a decision the server already makes. It is asked
              only when the name cannot become one (a name typed in Telugu script), when the
              server refused the one it would make, or when the owner chooses to. */}
          {!showSlug ? (
            derived && (
              /* A preview, never a promise: the server checks reserved names and
                 collisions, and may hand back a different one. */
              <p className="flex flex-wrap items-baseline gap-x-2 text-meta text-ink-muted">
                <span>
                  Your web address:{" "}
                  <code className="font-mono text-ink [overflow-wrap:anywhere]">/c/{derived}</code>
                </span>
                <SlugFree shown={answer?.available === true} />
                <button
                  type="button"
                  className="font-medium text-brand-strong underline underline-offset-2 touch:min-h-11 dark:text-brand-bright"
                  onClick={() => setEditingSlug(true)}
                >
                  Change
                </button>
              </p>
            )
          ) : (
          <Field
            id={FIELD_IDS.slug}
            label="Your web address"
            hint="It stays the same once your account is made."
            error={slugError}
          >
            {(props) => (
              <div className="mt-1 flex items-center gap-1">
                <span className="font-mono text-body text-ink-faint">/c/</span>
                <input
                  {...props}
                  {...valid.track("slug", "Choose a web address for your business.")}
                  required={mustChooseSlug}
                  minLength={mustChooseSlug ? 3 : undefined}
                  // A phone keyboard capitalises and "corrects" the first word of a text
                  // field, which turns a lowercase address into one the server refuses.
                  autoComplete="off"
                  autoCapitalize="none"
                  autoCorrect="off"
                  spellCheck={false}
                  enterKeyHint="next"
                  value={slug}
                  onChange={(e) => setSlug(e.target.value)}
                  placeholder={previewSlug(businessName) || "your-business"}
                  maxLength={40}
                  className={`${FIELD_FLUSH} font-mono`}
                />
              </div>
            )}
          </Field>
          )}
          {!showSlug && replaced !== null ? (
            <p role="status" className="-mt-3 text-meta text-ink-muted [overflow-wrap:anywhere]">
              /c/{replaced} is taken, so yours is this one.
            </p>
          ) : null}
          {showSlug && refused?.suggestion && slug.trim() !== refused.suggestion ? (
            <p className="-mt-3">
              <button
                type="button"
                className="press inline-flex min-h-8 items-center rounded-md text-meta font-medium text-brand-strong underline underline-offset-2 touch:min-h-11 dark:text-brand-bright"
                onClick={() => setSlug(refused.suggestion ?? "")}
              >
                Use {refused.suggestion}
              </button>
            </p>
          ) : showSlug && answer?.available === true && slug.trim() !== "" ? (
            <p className="-mt-3">
              <SlugFree shown />
            </p>
          ) : null}
          {showSlug && mustChooseSlug ? (
            <p className="-mt-3 text-meta text-ink-muted">
              Choose a web address: 3-40 characters of a-z, 0-9 and -.
            </p>
          ) : null}

          <Field
            id={FIELD_IDS.vertical_template}
            label="Kind of business"
            hint="Shapes your agent's questions and lead columns."
            error={
              valid.message("vertical_template") ??
              fieldMessage(fields, "vertical_template") ??
              (businessTypes.isError
                ? "Could not load the list. Reload the page."
                : undefined)
            }
          >
            {(props) => (
              <select
                {...props}
                {...valid.track("vertical_template", "Choose the kind of business you run.")}
                required
                value={vertical}
                onChange={(e) => setVertical(e.target.value)}
                className={FIELD}
              >
                <option value="" disabled>
                  {businessTypes.data ? "Choose one" : "Loading the kinds of business…"}
                </option>
                {businessTypes.data?.choices.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            )}
          </Field>

          <Field
            id={FIELD_IDS.billing_email}
            label="Billing email"
            hint="Optional — where invoices go."
            error={valid.message("billing_email") ?? fieldMessage(fields, "billing_email")}
          >
            {(props) => (
              <input
                {...props}
                {...valid.track("billing_email", "Enter the email address for invoices.")}
                type="email"
                autoComplete="email"
                autoCapitalize="none"
                autoCorrect="off"
                spellCheck={false}
                enterKeyHint="done"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="owner@example.com"
                className={FIELD}
              />
            )}
          </Field>

          <Field
            id={FIELD_IDS.partner_code}
            label="Partner code"
            hint="Optional — only if a partner sent you here."
            error={fieldMessage(fields, "partner_code")}
          >
            {(props) => (
              <input
                {...props}
                autoComplete="off"
                autoCapitalize="none"
                autoCorrect="off"
                spellCheck={false}
                enterKeyHint="done"
                maxLength={24}
                value={partnerCode}
                onChange={(e) => setPartnerCode(e.target.value)}
                className={FIELD}
              />
            )}
          </Field>

          {terms.data ? (
            <SignupTicks
              terms={terms.data}
              agreed={agreed}
              pledged={pledged}
              onAgreed={setAgreed}
              onPledged={setPledged}
              valid={valid}
              serverMessage={(name) => fieldMessage(fields, name)}
            />
          ) : terms.isError ? (
            <ProblemNotice error={terms.error} onRetry={() => void terms.refetch()} />
          ) : (
            <Skeleton rows={3} label="Loading the agreements…" />
          )}

          <div className="space-y-2">
            {/* Never disabled for the name rule: the field answers it in a sentence, and a
                button dead at one character said nothing at all. */}
            <ActionButton type="submit" status={signupFeedback.status} successLabel="Created">
              Set up my business
            </ActionButton>
            <p className="text-meta text-ink-faint">
              Free trial starts now, with test calls to your phone.
            </p>
            <p className="text-meta text-ink-faint">
              Calling customers opens after credit and verification.
            </p>
          </div>
        </form>
      </Card>
    </div>
  );
}

