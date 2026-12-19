"use client";

import { useState } from "react";

import { useQuery, type Query } from "@tanstack/react-query";

import { Section } from "@/components/console/section";
import { ProblemNotice, SECONDARY_BUTTON_SM, Skeleton, formatDuration } from "@/components/ui";
import { apiRequest, type Session } from "@/lib/api/client";
import { untilRefused } from "@/lib/api/queryRetry";
import type { components } from "@/lib/api/schema";
import { useLook } from "@/lib/look";

/**
 * What has been said so far on a call that is still on, for an operator viewing the account.
 * Closed until asked for, because every read is written to the audit log; open, it reads again
 * every few seconds until the call is over. Personal details are masked, as in every transcript.
 */

export const SO_FAR_TITLE = "Words so far";
const EVERY_MS = 10_000;

type WordsSoFar = components["schemas"]["CallWordsSoFarOut"];

export function WordsSoFarCard({ session, callId }: { session: Session; callId: string }) {
  const look = useLook();
  const [open, setOpen] = useState(false);
  const said = useQuery({
    queryKey: ["words-so-far", session.orgSlug, callId],
    queryFn: () => apiRequest<WordsSoFar>(session, `/v1/calls/${callId}/words-so-far`),
    enabled: open,
    refetchInterval: untilRefused((query: Query<WordsSoFar>) => (query.state.data?.live === false ? false : EVERY_MS)),
    refetchOnWindowFocus: false,
    gcTime: 0,
  });
  return (
    <Section
      title={SO_FAR_TITLE}
      panel={Boolean(look)}
      action={
        <button
          type="button"
          className={SECONDARY_BUTTON_SM}
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          {open ? "Hide" : "Show"}
        </button>
      }
    >
      {!open ? (
        <p className="text-meta text-ink-muted">Opening this is recorded. Personal details are masked.</p>
      ) : said.error && !said.data ? (
        <ProblemNotice error={said.error} onRetry={() => void said.refetch()} />
      ) : !said.data ? (
        <Skeleton rows={2} />
      ) : !said.data.live ? (
        <p className="text-body text-ink-muted">The call is over. Its transcript is on its way.</p>
      ) : said.data.turns.length === 0 ? (
        <p className="text-body text-ink-muted">Nothing said yet.</p>
      ) : (
        <ol className="max-h-80 space-y-2 overflow-y-auto" aria-label={SO_FAR_TITLE}>
          {said.data.turns.map((turn, index) => (
            <li key={index} className="text-body text-ink [overflow-wrap:anywhere]">
              <span className="text-meta text-ink-muted">
                {turn.speaker === "agent" ? "Agent" : "Caller"}{" "}
                <span className="tabular-nums">{formatDuration(Math.floor(turn.start_ms / 1000))}</span>
              </span>
              <br />
              {turn.text_redacted}
            </li>
          ))}
        </ol>
      )}
    </Section>
  );
}
