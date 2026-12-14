"use client";

/**
 * PEOPLE WAITING ON YOU: how many people reached the goal and how many call-backs agents
 * promised, as counts that open the Leads and Call-backs pages. The people themselves are
 * listed there, never here.
 */

import { ActionRow, ActionRows, RowActionFace } from "@/components/console/actionRow";
import { formatCount } from "@/components/ui";
import { useClientRealm } from "@/lib/api/session";
import { useLeadNouns } from "@/lib/businessCapabilities";

import { ImproveCard } from "../ImproveCard";
import { Quiet, WithAccountImprove, type AccountCardProps } from "./shared";

export const FOLLOW_UPS_TITLE = "People waiting on you";

export function FollowUpsCard({ slug }: AccountCardProps) {
  const { href } = useClientRealm();
  const nouns = useLeadNouns();
  return (
    <ImproveCard headingLevel={2} title={FOLLOW_UPS_TITLE} hint="Reach them while it still matters.">
      <WithAccountImprove label="Counting who is waiting">
        {({ follow_ups: f }) =>
          f.hot_leads === 0 && f.callbacks_due === 0 ? (
            <Quiet>No one is waiting on a follow-up or a call-back.</Quiet>
          ) : (
            <ActionRows label={FOLLOW_UPS_TITLE}>
              <Count
                value={f.hot_leads}
                words="reached the goal"
                href={href(`/c/${slug}/leads?status=hot`)}
                action={`Open these ${nouns.leads}`}
              />
              <Count
                value={f.callbacks_due}
                words={f.callbacks_due === 1 ? "call-back promised" : "call-backs promised"}
                href={href(`/c/${slug}/callbacks`)}
                action="Open Call-backs"
              />
            </ActionRows>
          )
        }
      </WithAccountImprove>
    </ImproveCard>
  );
}

function Count({ value, words, href, action }: { value: number; words: string; href: string; action: string }) {
  return (
    <ActionRow
      to={href}
      title={
        <>
          <span className="tabular-nums">{formatCount(value)}</span> {words}
          <span className="sr-only">. {action}</span>
        </>
      }
      action={
        <span aria-hidden>
          <RowActionFace>{action}</RowActionFace>
        </span>
      }
    />
  );
}
