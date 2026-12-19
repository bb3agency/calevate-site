"use client";

import Link from "next/link";
import { useEffect, useRef } from "react";

import { Panel } from "@/components/console/panel";
import { ProblemNotice, SECONDARY_BUTTON_SM, formatCountOf } from "@/components/ui";
import { useClientRealm, useClientSession } from "@/lib/api/session";
import { useStillInScripts, type ScriptStillSays } from "@/lib/api/stillInScripts";
import { ASSISTANT_NAME } from "@/lib/copilot/assistantName";
import { pipLocked, usePipConsent } from "@/lib/copilot/conversation";

/**
 * While Pip is off, an agent finds an answer only by the business's own words: nothing is sent to
 * be understood by meaning or put into another language (D-952, D-1142). Said once, beside the
 * switch that changes it, and not at all while the read is out.
 */
export function FindByMeaning() {
  const session = useClientSession();
  const { href } = useClientRealm();
  const consent = usePipConsent(session);
  if (consent.isError && !consent.data) {
    return (
      <ProblemNotice
        what={`We could not check whether ${ASSISTANT_NAME} is on`}
        error={consent.error}
        onRetry={() => void consent.refetch()}
      />
    );
  }
  if (!consent.data || !pipLocked(consent.data)) return null;
  return (
    <Panel className="flex flex-col items-start gap-3 sm:flex-row sm:items-center sm:justify-between">
      <p className="min-w-0 text-body text-ink">
        With {ASSISTANT_NAME} on, agents also find answers by meaning and in other languages.
        {consent.data.can_accept ? null : " The account owner can turn it on."}
      </p>
      {consent.data.can_accept ? (
        <Link
          href={href(`/c/${session.orgSlug}/assistant`)}
          className={`${SECONDARY_BUTTON_SM} shrink-0`}
        >
          Turn on {ASSISTANT_NAME}
        </Link>
      ) : null}
    </Panel>
  );
}

const PLACE: Record<ScriptStillSays["kind"], string> = {
  inbound_line: "inbound",
  campaign: "campaigns",
};

/** A removed price or number an owner's own script still says: a button for each script. */
export function StillInScripts() {
  const session = useClientSession();
  const { href } = useClientRealm();
  const { scripts, dismiss } = useStillInScripts(session.orgSlug);
  const top = useRef<HTMLDivElement>(null);
  const any = scripts.length > 0;
  // What was removed may be far down the page, and this is the one thing left to do about it.
  useEffect(() => {
    if (any) top.current?.scrollIntoView?.({ block: "center" });
  }, [any]);
  if (!any) return null;
  return (
    <div ref={top}>
    <Panel className="space-y-3">
      <p role="status" className="text-body text-ink">
        {scripts.length === 1 ? "One script still says" : `${formatCountOf(scripts.length, "script")} still say`}{" "}
        what you removed.
      </p>
      <ul className="divide-y divide-line border-y border-line">
        {scripts.map((script) => (
          <li key={script.id} className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 py-2.5">
            <span className="min-w-0 text-body text-ink [overflow-wrap:anywhere]">{script.name}</span>
            <Link
              href={href(`/c/${session.orgSlug}/${PLACE[script.kind]}/${script.id}`)}
              className={SECONDARY_BUTTON_SM}
            >
              Open script
            </Link>
          </li>
        ))}
      </ul>
      <button type="button" className={SECONDARY_BUTTON_SM} onClick={dismiss}>
        Done
      </button>
    </Panel>
    </div>
  );
}
