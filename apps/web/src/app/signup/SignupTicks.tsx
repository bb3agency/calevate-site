"use client";

import { useId } from "react";
import { ExternalLink } from "lucide-react";

import { FieldMessage, type FormValidation } from "@/components/formValidation";
import type { SignupTerms } from "@/lib/api/signup";

/** The ticks' names: the request fields they fill, so a server refusal lands beside them. */
export const AGREEMENTS_TICK = "agreements";
export const PLEDGE_TICK = "pledge";

const TICK_CLASS = "mt-0.5 h-4 w-4 shrink-0 accent-brand-strong touch:h-5 touch:w-5";
const LINK_CLASS =
  "inline-flex min-h-8 items-center gap-1 text-meta font-medium text-brand-strong underline underline-offset-2 touch:min-h-11 dark:text-brand-bright";

/**
 * THE TWO PROMISES A NEW OWNER MAKES, AS TWO TICKS (D-855: nothing hidden, nothing bundled).
 *
 * The agreements tick's label IS the server's acceptance statement, the wording whose version
 * the ledger records, with each document a link to read it in full. The pledge is printed
 * whole, as the verify-business screen prints it, above its own tick. Neither is pre-ticked,
 * and the form sends nothing until both are ticked.
 *
 * The links sit outside the `<label>`: a link inside a label is a second control in the
 * checkbox's name, and a tap on it would tick the box.
 */
export function SignupTicks({
  terms,
  agreed,
  pledged,
  onAgreed,
  onPledged,
  valid,
  serverMessage,
}: {
  terms: SignupTerms;
  agreed: boolean;
  pledged: boolean;
  onAgreed: (on: boolean) => void;
  onPledged: (on: boolean) => void;
  valid: FormValidation;
  /** The server's message for a tick, when its refusal named one. */
  serverMessage: (field: string) => string | undefined;
}) {
  return (
    <fieldset className="space-y-4">
      <legend className="text-heading text-ink">Before we set it up</legend>

      <div className="space-y-1.5">
        <label className="flex items-start gap-3 text-body text-ink">
          <input
            type="checkbox"
            required
            checked={agreed}
            onChange={(event) => onAgreed(event.target.checked)}
            className={TICK_CLASS}
            {...valid.field(AGREEMENTS_TICK, "Tick to accept the agreements.")}
          />
          <span>{terms.acceptance_statement}</span>
        </label>
        <ul className="flex flex-wrap gap-x-3 pl-7">
          {terms.documents.map((doc) => (
            <li key={doc.slug}>
              <a href={doc.href} target="_blank" rel="noreferrer" className={LINK_CLASS}>
                <span>
                  {doc.title}
                  <span className="sr-only"> (opens in a new tab)</span>
                </span>
                <ExternalLink aria-hidden className="h-3 w-3" />
              </a>
            </li>
          ))}
        </ul>
        {valid.error(AGREEMENTS_TICK) ?? <ServerMessage text={serverMessage(AGREEMENTS_TICK)} />}
      </div>

      <div className="space-y-2">
        <p className="text-body font-medium text-ink">The no-cold-calls pledge</p>
        {/* The server separates the pledge and the disclosure with a blank line (D-762). */}
        <blockquote className="max-w-prose whitespace-pre-line border-l-2 border-line pl-4 text-meta text-ink-muted">
          {terms.pledge_text}
        </blockquote>
        <label className="flex items-start gap-3 text-body text-ink">
          <input
            type="checkbox"
            required
            checked={pledged}
            onChange={(event) => onPledged(event.target.checked)}
            className={TICK_CLASS}
            {...valid.field(PLEDGE_TICK, "Tick to take the pledge.")}
          />
          <span>I take this pledge for my business.</span>
        </label>
        {valid.error(PLEDGE_TICK) ?? <ServerMessage text={serverMessage(PLEDGE_TICK)} />}
      </div>
    </fieldset>
  );
}

function ServerMessage({ text }: { text: string | undefined }) {
  const id = useId();
  if (!text) return null;
  return <FieldMessage id={id}>{text}</FieldMessage>;
}
