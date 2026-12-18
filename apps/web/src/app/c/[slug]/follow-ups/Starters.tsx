"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { LoaderCircle, Lock, Plus } from "lucide-react";

import { useActionFeedback, useOnePress } from "@/components/arc/feedback";
import { Section, TEXT_ACTION } from "@/components/console/section";
import { PipMark } from "@/components/illustration/pip";
import { PRIMARY_BUTTON, ProblemNotice, SECONDARY_BUTTON_SM, Skeleton } from "@/components/ui";
import type { Session } from "@/lib/api/client";
import {
  useCreateFollowUp,
  useFollowUpStarters,
  type FollowUpCreateIn,
  type FollowUpStarterOut,
} from "@/lib/api/followUps";
import { openAssistant } from "@/lib/copilot/launcher";
import { lookup } from "@/lib/lookup";

import { NEED_FIXES, triggerWords } from "./followUpCopy";

/** What "New Follow-up" puts in Pip's ask box. Prefilled, never sent. */
export const NEW_FOLLOW_UP_PROMPT = "Make a new Follow-up. Describe what should happen to a lead: ";

function withoutSummary(
  step: FollowUpStarterOut["steps"][number],
): FollowUpCreateIn["steps"][number] {
  const { summary, ...sent } = step;
  void summary;
  return sent;
}

/** Opens Pip with the request written; the owner finishes the sentence and presses Ask. */
export function NewFollowUpButton() {
  return (
    <button
      type="button"
      className={`${PRIMARY_BUTTON} inline-flex items-center gap-1.5`}
      onClick={() => openAssistant({ prompt: NEW_FOLLOW_UP_PROMPT })}
    >
      <PipMark size={16} className="shrink-0" />
      New Follow-up
    </button>
  );
}

const ROW = "py-3 first:pt-0 last:pb-0";
const TILE = "flex size-9 shrink-0 items-center justify-center rounded-md border";

/**
 * The ready-made Follow-ups, filled in for this account by the server. Choosing one makes
 * a DRAFT and opens it: nothing runs until the owner publishes it there. A starter the
 * account already has is not offered twice.
 */
export function Starters({
  session,
  href,
  taken,
}: {
  session: Session;
  href: (path: string) => string;
  taken: ReadonlySet<string>;
}) {
  const router = useRouter();
  const starters = useFollowUpStarters(session);
  const create = useCreateFollowUp(session);
  const feedback = useActionFeedback(create, { errorTitle: "Could not make that Follow-up" });
  const onePress = useOnePress();
  const [chosen, setChosen] = useState<string | null>(null);

  const choose = (starter: FollowUpStarterOut) =>
    onePress((release) => {
      setChosen(starter.key);
      create.mutate(
        {
          name: starter.name,
          trigger: starter.trigger,
          // `summary` is the server's line for showing a step; a step sent back may not carry it.
          steps: starter.steps.map(withoutSummary),
          settings: starter.settings,
          starter: starter.key,
        },
        { onSuccess: (made) => router.push(href(`/c/${session.orgSlug}/follow-ups/${made.id}`)), onError: release },
      );
    });

  const offered = starters.data?.items.filter((starter) => !taken.has(starter.key));
  if (offered && offered.length === 0) return null;

  return (
    <Section
      panel
      title="Ready-made"
      description="Start from one, then change it."
      // A one-off call list is a campaign; Follow-ups are journeys each lead goes through.
      action={
        <Link href={href(`/c/${session.orgSlug}/campaigns/new`)} className={TEXT_ACTION}>
          Calling a list once? Use a campaign
        </Link>
      }
    >
      {starters.isLoading ? (
        <Skeleton rows={3} label="Loading the ready-made Follow-ups" />
      ) : starters.error ? (
        <ProblemNotice error={starters.error} onRetry={() => void starters.refetch()} />
      ) : offered ? (
        <ul className="divide-y divide-line">
          {offered.map((starter) => {
            if (!starter.available) {
              return (
                <li key={starter.key} className={ROW}>
                  <NeedsCard starter={starter} href={href} slug={session.orgSlug} />
                </li>
              );
            }
            const busy = feedback.status === "pending" && chosen === starter.key;
            // Made and on its way to its own page: another press would make a second one.
            const locked = feedback.status === "pending" || create.isSuccess;
            // A card, not `ActionButton`: its faces are one line and this holds three. It
            // follows the same convention by hand: `aria-disabled` keeps it in the tab order,
            // the press is refused in script, and the card being made spins.
            return (
              <li key={starter.key} className={ROW}>
                <button
                  type="button"
                  aria-disabled={locked || undefined}
                  aria-busy={busy || undefined}
                  onClick={() => {
                    if (!locked) choose(starter);
                  }}
                  aria-label={`Use ready-made: ${starter.name}`}
                  className={`group/starter press relative isolate flex w-full items-center gap-3 text-left before:pointer-events-none before:absolute before:-inset-x-3 before:-inset-y-3 before:z-below before:rounded-md before:transition-colors before:duration-(--duration-fast) focus-visible:outline-none focus-visible:before:ring-2 focus-visible:before:ring-brand touch:min-h-11 ${
                    busy ? "cursor-progress" : locked ? "cursor-not-allowed opacity-60" : "hover:before:bg-ink/[0.03]"
                  }`}
                >
                  <span aria-hidden className={`${TILE} border-line bg-surface text-brand-strong`}>
                    {busy ? <LoaderCircle className="size-4 motion-safe:animate-spin" /> : <Plus className="size-4" />}
                  </span>
                  <span className="flex min-w-0 flex-1 flex-wrap items-center gap-x-6 gap-y-0.5">
                    <span className="min-w-0 flex-auto basis-60">
                      <span className="block font-semibold text-ink">{busy ? "Making it…" : starter.name}</span>
                      <span className="block text-meta text-ink-muted">{starter.description}</span>
                    </span>
                    <span className="text-meta text-ink-muted sm:text-right">
                      {triggerWords(starter.trigger)} · {starter.steps.length}{" "}
                      {starter.steps.length === 1 ? "step" : "steps"}
                    </span>
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      ) : null}
    </Section>
  );
}

/**
 * A ready-made Follow-up the account cannot use yet: what it is, and one button per thing
 * it needs (`needs`). Not a button itself — making it now would make a draft that cannot
 * publish.
 */
function NeedsCard({
  starter,
  href,
  slug,
}: {
  starter: FollowUpStarterOut;
  href: (path: string) => string;
  slug: string;
}) {
  return (
    <div className="flex items-center gap-3">
      <span aria-hidden className={`${TILE} border-transparent bg-chip-neutral text-ink-muted`}>
        <Lock className="size-4" />
      </span>
      <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-6 gap-y-1.5">
        <div className="min-w-0 flex-auto basis-60">
          <p className="font-semibold text-ink">{starter.name}</p>
          <p className="text-meta text-ink-muted">{starter.description}</p>
        </div>
        <p className="flex flex-wrap gap-2">
          {starter.needs.map((need) => {
            const fix = lookup(NEED_FIXES, need);
            return fix ? (
              <Link key={need} href={href(`/c/${slug}/${fix.path}`)} className={SECONDARY_BUTTON_SM}>
                {fix.label}
              </Link>
            ) : null;
          })}
        </p>
      </div>
    </div>
  );
}
