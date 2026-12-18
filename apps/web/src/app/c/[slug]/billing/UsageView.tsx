"use client";

import { Disclosure } from "@/components/ui";
import type { CreditPacks } from "@/lib/api/billing";
import type { Session } from "@/lib/api/client";
import { useClientRealm } from "@/lib/api/session";
import type { Wallet } from "@/lib/api/wallet";

import { CostPerResult } from "./CostPerResult";
import { SpendOverTime } from "./SpendChart";
import { UsageTab } from "./UsageTab";
import { VoiceTiers } from "./VoiceTiers";
import { WhatCallsCost } from "./WhatCallsCost";
import { LotsPanel } from "./LotsPanel";
import { WhereItWent } from "./WhereItWent";
import type { TierLabels, WalletLots } from "./lots";

export const RATES_TITLE = "Voices and rates";
export const RATES_SUBTITLE = "Clear or Studio, and how calls are charged";

/**
 * The Usage view: spending over time, this month's charges and limit, then — for a
 * prepaid wallet — where the credit went, Clear against Studio, and how calls are charged.
 *
 * The wallet panels render only for a PREPAID account: an invoiced one has no credit to
 * draw down and no packs to price, and a rate card on its screen would be a price for
 * something it cannot buy.
 */
export function UsageView({
  session,
  slug,
  month,
  onMonthChange,
  billingAllowed,
  wallet,
  lots,
  card,
  labels,
}: {
  session: Session;
  slug: string;
  month: string;
  onMonthChange: (month: string) => void;
  /** `billing:read`, or `null` while `/v1/me` is in flight. */
  billingAllowed: boolean | null;
  wallet: Wallet | undefined;
  /** The credit, purchase by purchase; absent for an account with no wallet. */
  lots: WalletLots | undefined;
  card: CreditPacks | undefined;
  labels: TierLabels | undefined;
}) {
  const { href } = useClientRealm();
  return (
    <div className="flex flex-col gap-(--panel-gap)">
      {/* Owner-only. A refused session gets one sentence, from `UsageTab` below, not two. */}
      {billingAllowed !== false && (
        <SpendOverTime session={session} allowed={billingAllowed} />
      )}
      <CostPerResult
        session={session}
        allowed={billingAllowed}
        goalsHref={href(`/c/${slug}/settings/lead-details`)}
      />
      <UsageTab
        session={session}
        slug={slug}
        month={month}
        onMonthChange={onMonthChange}
        refused={billingAllowed === false}
      />
      {wallet?.prepaid && (
        <>
          {/* Owner figures: sent only once `/v1/me` says this session may read them. */}
          {billingAllowed === true && <WhereItWent session={session} />}
          {lots ? <LotsPanel lots={lots} /> : null}
          {/* Reference, not this month's figures: closed until asked for, so a phone does
              not scroll past two rate tables to reach nothing (e2e audit OB-15). */}
          <Disclosure title={RATES_TITLE} subtitle={RATES_SUBTITLE}>
            <div className="space-y-6">
              {billingAllowed === true && (
                <VoiceTiers session={session} agentsHref={href(`/c/${slug}/agents`)} />
              )}
              <WhatCallsCost card={card} labels={labels} />
            </div>
          </Disclosure>
        </>
      )}
    </div>
  );
}
