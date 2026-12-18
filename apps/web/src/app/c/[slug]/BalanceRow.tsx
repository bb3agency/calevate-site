"use client";

import Link from "next/link";
import { Wallet as WalletIcon } from "lucide-react";

import { SIDEBAR_ROW_CLASS } from "@/components/sidebarCollapse";
import { NOTICE_DOT, formatINR } from "@/components/ui";
import { useWriteAccess } from "@/lib/api/hooks";
import { useClientRealm } from "@/lib/api/session";
import { minutesLeftPhrase, useWallet, walletState } from "@/lib/api/wallet";

import { trialLabels, trialView } from "./TrialBanner";

/**
 * What is left to call with, in the phone's menu. The bar there has room for a figure only, so the
 * full words the wide bar prints ("About 171 to 240 minutes left", "Trial · 5 days · 14 min")
 * stand here, on every screen.
 */
export function BalanceRow({ slug, onOpen }: { slug: string; onOpen: () => void }) {
  const { session, href } = useClientRealm();
  const wallet = useWallet(session).data;
  const billing = useWriteAccess(session, "billing:read", "see what calls cost").allowed;
  if (!wallet) return null;
  const trial = trialView(wallet);
  const state = walletState(wallet);
  const urgent = state === "low" || state === "stopped";
  let words: string;
  if (trial !== null) {
    words = trial.kind === "ended" ? "Trial ended" : trialLabels(trial.trial).full;
  } else {
    // A healthy balance is for the people who may see money, as in the bar; a low one is for everyone.
    if (state === "not-prepaid" || (!billing && !urgent)) return null;
    words = state === "stopped" ? "Calls stopped" : (minutesLeftPhrase(wallet) ?? `${formatINR(wallet.balance_inr)} left`);
  }
  return (
    <Link
      href={href(`/c/${slug}/billing?tab=credits`)}
      onClick={onOpen}
      className={`${SIDEBAR_ROW_CLASS} w-full text-ink-muted transition-colors hover:bg-ink/[0.04] hover:text-ink sm:hidden`}
    >
      <WalletIcon aria-hidden className="h-4 w-4 shrink-0" />
      {/* Not `SidebarLabel`, which keeps to one line: "About 171 to 240 minutes left" was cut there. */}
      <span className="min-w-0 flex-1 leading-5">{words}</span>
      {urgent ? (
        <span aria-hidden className={`ml-auto h-2 w-2 shrink-0 rounded-full ${NOTICE_DOT[state === "stopped" ? "stop" : "warn"]}`} />
      ) : null}
    </Link>
  );
}
