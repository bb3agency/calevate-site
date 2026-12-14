"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";

import { ExistingNumberGuide } from "@/components/forwarding/ExistingNumberGuide";
import { dismissExistingNumberPrompt } from "@/components/forwarding/ExistingNumberPrompt";
import { PageTop } from "@/components/console/pageTop";
import { PageStack, Panel } from "@/components/console/panel";
import { NoticeBox, PRIMARY_BUTTON, ProblemNotice, RestrictionNote, SECONDARY_BUTTON, Skeleton } from "@/components/ui";
import { useForwarding } from "@/lib/api/forwarding";
import { useWriteAccess } from "@/lib/api/hooks";
import { useClientRealm } from "@/lib/api/session";
import { EXISTING_SECTION } from "@/lib/phoneNumbersSection";

import { SETUP } from "../../_ui/copy";
import { Why } from "@/components/why";

/**
 * ONBOARDING: "Use your existing number" (D-746), offered once the business has its
 * Calevate number. Skippable; skipping only hides the prompt on this device.
 */
export function ExistingNumberScreen() {
  const { session, href } = useClientRealm();
  const router = useRouter();
  const slug = session.orgSlug;
  const forwarding = useForwarding(session);
  const write = useWriteAccess(session, "org:manage", "set up your existing number");
  const settings = href(`/c/${slug}/phone-number?section=${EXISTING_SECTION}`);
  const leave = () => {
    dismissExistingNumberPrompt(slug);
    router.push(href(`/c/${slug}`));
  };

  let body;
  if (forwarding.isLoading) {
    body = (
      <Panel>
        <Skeleton rows={4} label="Loading your numbers" />
      </Panel>
    );
  } else if (forwarding.error || !forwarding.data) {
    body = (
      <Panel>
        <ProblemNotice what="Your numbers did not load." error={forwarding.error ?? new Error("Your numbers did not load.")} onRetry={() => void forwarding.refetch()} />
      </Panel>
    );
  } else if (forwarding.data.calevate_numbers.length === 0) {
    body = (
      <Panel>
        <NoticeBox
          tone="neutral"
          title={SETUP.needNumber}
          action={
            <Link href={href(`/c/${slug}/phone-number`)} className={PRIMARY_BUTTON}>
              {SETUP.needNumberAction}
            </Link>
          }
          info="Your existing number forwards its calls to it."
        />
      </Panel>
    );
  } else if (forwarding.data.lines.length > 0) {
    body = (
      <Panel>
        <NoticeBox
          tone="ok"
          title={SETUP.existingDone}
          action={
            <Link href={settings} className={SECONDARY_BUTTON}>
              {SETUP.existingSettings}
            </Link>
          }
        />
      </Panel>
    );
  } else {
    const target = forwarding.data.calevate_numbers[0]!;
    // The step flow draws its own sheet, so it stands on the canvas, no wider than its fields need.
    body = (
      <div className="w-full max-w-3xl [--scroll-ground:var(--surface)]">
        <ExistingNumberGuide
          session={session}
          calevateNumber={target.e164}
          calevateNumberId={target.id}
          allowed={write.allowed}
          testingAvailable={forwarding.data.testing_available}
          onSkip={leave}
          onDone={() => router.push(settings)}
        />
      </div>
    );
  }

  return (
    <PageStack>
      <PageTop
        title={SETUP.existingTitle}
        back={{ href: settings, label: "Phone numbers" }}
        summary={SETUP.existingHint}
      />
      <div className="-mt-4">
        <Why label={SETUP.existingWhy}>Your phone forwards its calls to your agent.</Why>
      </div>
      <Panel className="empty:hidden">
        <RestrictionNote reason={write.reason} />
      </Panel>
      {body}
    </PageStack>
  );
}
