"use client";

import {
  identityAnswerPending,
  useAdminAccess,
  useAdminMe,
} from "@/app/admin/access";
import { PageTop } from "@/components/console/pageTop";
import { PageStack } from "@/components/console/panel";
import { useComparisonRounds, useComparisonSetup } from "@/lib/api/opsVoiceComparison";
import { RestrictionNote } from "@/components/ui";
import { useCopilotSurface } from "@/lib/copilot/registry";

import { VoiceComparisonScreen } from "./VoiceComparisonScreen";

/**
 * The blind voice comparison (D-946): Cartesia and Sarvam voices on the same Telugu lines,
 * rated without knowing which provider spoke, to decide Studio's voice provider. No client
 * is affected by anything here.
 *
 * `ops:manage` gates every read, asked of `GET /v1/admin/me` first so a session without it
 * sends nothing it can only be refused. No `<h1>`: the shell prints the nav label.
 */
export default function VoiceComparisonPage() {
  const access = useAdminAccess("ops:manage", "run the blind voice comparison");
  const identityLoading = identityAnswerPending(useAdminMe());
  const ready = !identityLoading && !access.refused;

  useCopilotSurface({
    route: "/admin/ops/voice-comparison",
    title: "Voice comparison",
    realm: "admin",
    fields: [],
    // Nothing here is the assistant's to fill: a rating is the listener's own judgement.
    apply: () => undefined,
    facts: [
      {
        key: "blind",
        label: "Providers",
        value: "hidden until the round is finished",
      },
    ],
  });

  // The same queries the screen reads, so the sentence costs no request of its own.
  const setup = useComparisonSetup(ready).data;
  const rounds = useComparisonRounds(ready).data?.rounds;
  const finished = rounds?.filter((round) => round.finished_at).length ?? 0;

  return (
    <PageStack>
      <PageTop
        summary={
          <>
            {setup && rounds ? (
              <>
                {[setup.sarvam_ready, setup.cartesia_ready, setup.gnani_ready].filter(Boolean).length > 1
                  ? "Ready to compare. "
                  : ""}
                <b>
                  {rounds.length} {rounds.length === 1 ? "round" : "rounds"}
                </b>{" "}
                so far, {finished} finished.{" "}
              </>
            ) : null}
            Hear Cartesia, Sarvam and Gnani on the same lines, blind. No client is affected.
          </>
        }
      />
      {access.refused ? (
        <RestrictionNote reason={access.reason} />
      ) : (
        <VoiceComparisonScreen enabled={ready} />
      )}
    </PageStack>
  );
}
