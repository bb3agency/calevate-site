"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { CheckCircle2, TriangleAlert } from "lucide-react";

import type { AdminAccess } from "@/app/admin/access";
import { configHref } from "@/app/admin/ops/config/configSections";
import { HAIRLINE_LIST } from "@/components/admin/kit";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { Drawer } from "@/components/console/drawer";
import { TEXT_ACTION } from "@/components/console/section";
import { StatusPill } from "@/components/console/statusPill";
import {
  FIELD,
  FIELD_HINT,
  FIELD_LABEL,
  NoticeBox,
  ProblemNotice,
  Skeleton,
  formatCount,
  formatIST,
  formatRupeeRateExact,
} from "@/components/ui";
import {
  useCheckLoopPlace,
  useLoopPlaces,
  useMoveLoop,
  type LoopCheck,
  type LoopHosting,
  type LoopPlace,
  type LoopPlaces,
  type VoiceServer,
} from "@/lib/api/loopPlace";

const NAME: Record<LoopPlace, string> = {
  own_server: "Our own server",
  pipecat_cloud: "Pipecat Cloud",
};
const IN_SENTENCE: Record<LoopPlace, string> = {
  own_server: "our own server",
  pipecat_cloud: "Pipecat Cloud",
};

const STEP: Record<LoopCheck["steps"][number]["step"], string> = {
  address: "Address",
  answers: "Answers",
  opens: "Opens a call",
  secret: "Our secret",
  signature: "Signed calls",
  version: "Version",
};

/**
 * Where the next call goes, and the one action that changes it. Both places stand side by side:
 * each can be checked with a call nobody is on, and the one not in use takes the calls in one press.
 */
export function LoopHome({ access }: { access: AdminAccess }) {
  const places = useLoopPlaces();
  const [moving, setMoving] = useState<LoopPlace | null>(null);
  if (places.error !== null && !places.data) {
    return <ProblemNotice error={places.error} onRetry={() => void places.refetch()} />;
  }
  if (!places.data) return <Skeleton rows={4} label="Reading where calls go" />;
  const held = places.data;
  return (
    <div className="space-y-6">
      {held.next_call !== held.runs_on && (
        <NoticeBox tone="warn" title="Our server takes no calls, so Pipecat Cloud does">
          <p className="mt-1">They come back by themselves when it answers.</p>
        </NoticeBox>
      )}
      <section aria-labelledby="loop-home" className="space-y-1">
        <h3 id="loop-home" className="text-body font-semibold text-ink">
          Where calls go
        </h3>
        <ul className={HAIRLINE_LIST}>
          {held.places.map((place) => (
            <PlaceRow
              key={place.place}
              place={place}
              takesNext={held.next_call === place.place}
              standInReady={held.stand_in_ready}
              access={access}
              onMove={() => setMoving(place.place)}
            />
          ))}
        </ul>
        {held.server && <ServerLine server={held.server} />}
      </section>
      <Hosting hosting={held.hosting} />
      {moving && <MoveDrawer to={moving} onClose={() => setMoving(null)} />}
    </div>
  );
}

function PlaceRow({
  place,
  takesNext,
  standInReady,
  access,
  onMove,
}: {
  place: LoopPlaces["places"][number];
  takesNext: boolean;
  standInReady: boolean;
  access: AdminAccess;
  onMove: () => void;
}) {
  const check = useCheckLoopPlace();
  const feedback = useActionFeedback(check, { errorDisplay: "inline" });
  const standsBy = !place.in_use && place.place === "pipecat_cloud" && standInReady;
  const state = takesNext
    ? "Calls go here"
    : place.in_use
      ? "Takes no calls"
      : standsBy
        ? "Stands by"
        : place.set_up
          ? "Not in use"
          : "Not set up";
  return (
    <li className="space-y-3 py-4">
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
        <div className="min-w-0 space-y-0.5">
          <div className="flex flex-wrap items-center gap-2">
            <p className="text-body font-medium text-ink">{NAME[place.place]}</p>
            <StatusPill tone={takesNext ? "ok" : place.in_use ? "stop" : "neutral"}>{state}</StatusPill>
          </div>
          <p className="text-meta text-ink-muted [overflow-wrap:anywhere]">
            {place.address ?? "Its address is not saved. Add it below."}
          </p>
          {standsBy && (
            <p className="text-meta text-ink-muted">Takes new calls if our server is down or full.</p>
          )}
        </div>
        {place.set_up && (
          <div className="flex flex-wrap gap-2">
            <ActionButton
              variant="secondary-sm"
              status={feedback.status}
              pendingLabel="Checking…"
              successLabel="Checked"
              disabled={!access.allowed}
              title={access.reason ?? undefined}
              aria-label={`Check ${IN_SENTENCE[place.place]}`}
              onClick={() => feedback.run(place.place)}
            >
              Check
            </ActionButton>
            {!place.in_use && (
              <ActionButton
                variant="secondary-sm"
                disabled={!access.allowed}
                title={access.reason ?? undefined}
                onClick={onMove}
              >
                Move calls here
              </ActionButton>
            )}
          </div>
        )}
      </div>
      {check.isPending && place.place === "pipecat_cloud" && (
        <p className="text-meta text-ink-muted">Starting a copy there. This can take a minute.</p>
      )}
      {check.error !== null && <ProblemNotice error={check.error} />}
      {check.data && !check.isPending && <Steps found={check.data} />}
    </li>
  );
}

function Steps({ found }: { found: LoopCheck }) {
  return (
    <ul role="status" className="space-y-1.5">
      {found.steps.map((step) => (
        <li key={step.step} className="flex items-start gap-2 text-meta text-ink-muted">
          {step.ok ? (
            <CheckCircle2 aria-hidden className="mt-0.5 h-3.5 w-3.5 shrink-0 text-brand-strong" />
          ) : (
            <TriangleAlert aria-hidden className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warn" />
          )}
          <span className="min-w-0 [overflow-wrap:anywhere]">
            <span className="font-medium text-ink">{STEP[step.step]}.</span> {step.said}
          </span>
        </li>
      ))}
    </ul>
  );
}

/** What our server last said of itself. Its alarms judge the same figures. */
function ServerLine({ server }: { server: VoiceServer }) {
  return (
    <p className="pt-2 text-meta tabular-nums text-ink-muted">
      Our server: disk {server.disk_percent}% used, {server.steal_percent}% of its processor taken by
      others, {formatCount(server.memory_free_mb)} MB free. Told us {formatIST(server.told_at)}.
    </p>
  );
}

/**
 * The server checks again as it moves them, so a check passed here is never what they rest on. Only
 * an older version may be passed over: the two sides ignore what they do not know of each other.
 */
function MoveDrawer({ to, onClose }: { to: LoopPlace; onClose: () => void }) {
  const check = useCheckLoopPlace();
  const move = useMoveLoop();
  const feedback = useActionFeedback(move, {
    errorDisplay: "inline",
    successToast: `New calls go to ${IN_SENTENCE[to]}`,
    successDescription: "Calls in progress finish where they are.",
  });
  const [reason, setReason] = useState("");
  const { mutate } = check;
  useEffect(() => mutate(to), [mutate, to]);
  useEffect(() => {
    if (feedback.status === "success") onClose();
  }, [feedback.status, onClose]);
  const said = reason.trim();
  const older = check.data?.only_version === true;
  return (
    <Drawer
      open
      onClose={onClose}
      dirty={said.length > 0 && feedback.status === "idle"}
      title={`Move calls to ${IN_SENTENCE[to]}`}
      description="New calls go there at once. Calls in progress finish where they are."
      footer={
        <>
          <ActionButton variant="secondary" onClick={onClose} disabled={move.isPending}>
            Cancel
          </ActionButton>
          <ActionButton
            status={feedback.status}
            pendingLabel="Moving…"
            disabled={said.length < 3 || !(check.data?.ok || older)}
            onClick={() => feedback.run({ place: to, reason: said, despite_version: older })}
          >
            {older ? "Move anyway" : "Move calls"}
          </ActionButton>
        </>
      }
    >
      <div className="space-y-6">
        {check.error !== null && (
          <ProblemNotice error={check.error} onRetry={() => check.mutate(to)} />
        )}
        {check.isPending && <Skeleton rows={4} label="Trying a call nobody is on" />}
        {check.data && !check.isPending && (
          <div className="space-y-3">
            <Steps found={check.data} />
            {!check.data.ok && !older && (
              <ActionButton variant="secondary-sm" onClick={() => check.mutate(to)}>
                Check again
              </ActionButton>
            )}
          </div>
        )}
        <label className="block">
          <span className={FIELD_LABEL}>Why</span>
          <input
            type="text"
            value={reason}
            maxLength={300}
            onChange={(event) => setReason(event.target.value)}
            className={FIELD}
          />
          <span className={FIELD_HINT}>Kept in the audit log.</span>
        </label>
        {move.error !== null && <ProblemNotice error={move.error} />}
      </div>
    </Drawer>
  );
}

const RATES = configHref("voice-engine", { panel: "engine_minute_price" });

function cheaper(from: number | null): string {
  const counted = "Pipecat Cloud is counted with one copy kept ready.";
  if (from === null) return counted;
  if (from === 0) return `Our server is the cheaper at any number of minutes. ${counted}`;
  return `Our server is the cheaper from ${formatCount(from)} minutes a month. ${counted}`;
}

/** Each place's hosting for one minute, at this month's minutes and a few others. */
function Hosting({ hosting }: { hosting: LoopHosting }) {
  const missing = [
    ...(hosting.server_inr_month === null ? ["our server's monthly rent"] : []),
    ...(hosting.cloud_inr_per_min === null || hosting.cloud_ready_inr_month === null
      ? ["Pipecat Cloud's minutes"]
      : []),
  ];
  const price = (value: string | null) => (value === null ? "—" : formatRupeeRateExact(value));
  return (
    <section aria-labelledby="loop-hosting" className="space-y-3">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h3 id="loop-hosting" className="text-body font-semibold text-ink">
          What hosting a minute costs
        </h3>
        <Link href={RATES} className={TEXT_ACTION}>
          Per-minute rates
        </Link>
      </div>
      {missing.length > 0 && (
        <p className="text-meta font-medium text-warn">Not recorded yet: {missing.join(" and ")}.</p>
      )}
      <table aria-labelledby="loop-hosting" className="w-full text-meta tabular-nums">
        <thead>
          <tr className="text-ink-muted">
            <th scope="col" className="py-1.5 pr-3 text-left font-medium">
              Minutes a month
            </th>
            <th scope="col" className="py-1.5 pr-3 text-right font-medium">
              Our server
            </th>
            <th scope="col" className="py-1.5 text-right font-medium">
              Pipecat Cloud
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-line border-t border-line">
          {hosting.at.map((row, index) => (
            <tr key={index === 0 ? "now" : row.minutes}>
              <th scope="row" className="py-1.5 pr-3 text-left font-normal text-ink">
                {formatCount(row.minutes)}
                {index === 0 && <span className="text-ink-muted"> so far this month</span>}
              </th>
              <td className="py-1.5 pr-3 text-right text-ink">{price(row.server_inr_per_min)}</td>
              <td className="py-1.5 text-right text-ink">{price(row.cloud_inr_per_min)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="text-meta text-ink-muted">{cheaper(hosting.breakeven_minutes)}</p>
      {hosting.prices_with_hosting.length > 0 && (
        <p className="text-meta text-warn">
          The {hosting.prices_with_hosting.join(" and ")}{" "}
          {hosting.prices_with_hosting.length === 1 ? "rate still holds" : "rates still hold"} Pipecat
          Cloud&apos;s minute.{" "}
          <Link href={RATES} className="font-medium underline underline-offset-4">
            Record again without it
          </Link>
        </p>
      )}
    </section>
  );
}
