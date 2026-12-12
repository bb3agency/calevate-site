"use client";

import { RowLink } from "@/components/console/checklist";
import { NoticeBox } from "@/components/ui";
import { useClientRealm } from "@/lib/api/session";
import { useShellWallet } from "@/lib/api/wallet";

/** What a free-trial account cannot use yet, in the client's words (D-697). */
export const TRIAL_LOCK_COPY = {
  numbers: {
    title: "Your own phone number comes after the trial",
    body: "Test calls ring from a shared WHYB Voice number until then.",
    info: "Add credit, verify your business, then buy a number in its name.",
  },
  campaigns: {
    title: "Campaigns open once you add credit",
    body: "Try your agents with test calls for now.",
    info: "Add credit and verify your business to call your leads.",
  },
  kyc: {
    title: "Business verification opens once you add credit",
    body: "Test calls work now.",
    /** Said instead of `body` while the pledge is still owed: self-serve owners take it at
     *  signup (D-1116), owners of accounts our team made take it here. */
    pledgeDueBody: "Accept the no-cold-calls promise below. Test calls work now.",
    info: "Verifying your business comes next, after you add credit.",
  },
  agents: {
    title: "Your agents can place test calls during the trial",
    body: "Answering calls needs your own number, after the trial.",
    info: "Add credit and verify your business first. Until then, test an agent that places calls.",
  },
} as const;

export type TrialLock = keyof typeof TRIAL_LOCK_COPY;

/**
 * Said at the top of a screen a free-trial account cannot use yet: why, and the one step
 * that opens it. Renders nothing for any other account, and nothing until the shell's wallet
 * read has answered; it never asks for the wallet itself (`useShellWallet`).
 */
export function TrialLockNotice({ lock, body }: { lock: TrialLock; body?: string }) {
  const { session, href } = useClientRealm();
  const wallet = useShellWallet(session);
  if (wallet === undefined || wallet.trial?.test_calls_only !== true) return null;
  const copy = TRIAL_LOCK_COPY[lock];
  return (
    <NoticeBox
      tone="neutral"
      title={copy.title}
      info={copy.info}
      action={<RowLink href={href(`/c/${session.orgSlug}/billing?tab=credits`)}>Add credit to go live</RowLink>}
    >
      {body ?? copy.body}
    </NoticeBox>
  );
}
