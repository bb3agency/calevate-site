"use client";

import Link from "next/link";
import { use, useState } from "react";

import { EmptyState } from "@/components/console/emptyState";
import { InfoTip } from "@/components/console/infoTip";
import { PageTop } from "@/components/console/pageTop";
import { PageStack, Panel } from "@/components/console/panel";
import { Section } from "@/components/console/section";
import {
  FIELD,
  FIELD_HINT,
  FIELD_LABEL,
  MonoValue,
  NoticeBox,
  ProblemNotice,
  RestrictionNote,
  Skeleton,
  formatIST,
} from "@/components/ui";
import { ActionButton, useActionFeedback, type FeedbackStatus } from "@/components/arc/feedback";
import { RadioGroup } from "@/components/arc/radio-group";
import { useTenant } from "@/lib/api/admin";
import {
  REASON_MAX,
  flagBlockReason,
  projectedState,
  useFeatureFlags,
  useSetFeatureFlag,
  type FeatureFlag,
  type FeatureFlagIn,
} from "@/lib/api/featureFlags";
import { useCopilotSurface } from "@/lib/copilot/registry";
import { noFill } from "@/lib/copilot/types";

import { useAdminAccess } from "@/app/admin/access";
import { Term } from "@/lib/glossary";
import { useUnsavedGuard } from "@/lib/useUnsavedGuard";
import { resetIfSettled } from "@/app/admin/resetIfSettled";

import { StatusPill, SavedNote } from "@/components/admin/kit";

/**
 * Per-tenant feature flags (SURFACES §1) — read them, and flip one.
 *
 * **What a flag is here, said on the screen rather than only in the code.** These are OUR
 * switches on OUR product behaviour for ONE client: a beta, a debug view. They are not
 * the platform switches (`/admin/ops`), not the client's plan, and — the one an operator
 * must never assume — they cannot turn a compliance control off. The panel at the top
 * says so, because the person most likely to look for such a switch is the person on a
 * support call being asked for one.
 *
 * **Resolution is stated, not implied.** Every row shows three separate facts: what the
 * platform does by default, what this client's stored override says (or that they have
 * none), and the resolved answer. A client pinned to the value the default happens to
 * have today is NOT the same as a client with no row — the next change to the default
 * reaches one and not the other — so the screen shows both rather than collapsing them
 * into one green tick.
 *
 * **`consumed_by` is on screen.** A flag can be declared before the code that reads it
 * exists; that is how a flag lands ahead of its feature. But an operator flipping a
 * switch that nothing reads, believing they enabled something for a client on the phone,
 * is the failure this field prevents — so a flag with no consumer says "nothing reads
 * this yet" beside its own control, in the amber tone the console uses for "true but
 * not what you were hoping".
 *
 * **§52.** Loading is a skeleton. A failed read is a REFUSAL and the forms are withheld
 * with it — not disabled, not empty: this write replaces whatever is on file, and
 * deciding while the current state is unreadable can silently reverse a colleague's
 * change. There is no default state anywhere on this screen, and no `?? false`.
 *
 * **The permission is answered before the click.** `admin:tenants` is what the route
 * requires; `useAdminAccess` reads the admin realm's own identity, so a session that may
 * not write sees a disabled control with its reason rather than a 403 that reads like a
 * fault. The READ is `org:read`, which both admin roles hold — see `apps/api/flags/
 * routes.py` on why a GET must not carry a mutating permission (D-22).
 */
export default function FeatureFlagsPage({
  params,
}: {
  // Next 15: `params` is a Promise in every page, unwrapped with React's `use()` in a
  // client component — nextjs.org/docs/app/api-reference/file-conventions/dynamic-routes.
  params: Promise<{ tenantId: string }>;
}) {
  const { tenantId } = use(params);
  const tenantQuery = useTenant(tenantId);
  const tenant = tenantQuery.data;
  const flags = useFeatureFlags(tenantId);
  // The mutation lives HERE rather than inside each row, for the reason the KYC
  // screen states: a successful write invalidates the list, the row is
  // remounted by its key to pick up the new state, and a mutation held inside it would be
  // remounted with it — taking the confirmation down at the moment the write landed.
  const set = useSetFeatureFlag(tenantId);
  const setFeedback = useActionFeedback(set, { errorDisplay: "inline" });
  const write = useAdminAccess("admin:tenants", "change a client's feature flags");

  /*
   * THE FLAG TABLE, DECLARED TO THE SCREEN ASSISTANT.
   *
   * One tenant, named by the route, so the same scoping argument the client-detail screen
   * makes applies unchanged. Nothing here is personal: a flag is a machine name, a boolean
   * and a provenance.
   *
   * THE RESOLVED ANSWER IS SENT WITH ITS PROVENANCE, never on its own. The screen's whole
   * reason for existing (see the nav comment on `/admin/tenants/{id}`) is that a row
   * showing only "on" reads as a switch nobody set, and an assistant told "on" would
   * repeat the same half-fact back. So each flag goes as
   * `<resolved> (platform default <x>, override <y>)`.
   *
   * NO FIELDS. Every write here is a switch plus a REASON that goes into the audit log
   * under the operator's name, and the screen deliberately shows the projected state
   * before the click; a fill would be the assistant flipping a client's behaviour with a
   * justification it wrote for itself. The `reason` box is left out for the same reason
   * the DNC one is — free text, and free text about a client is where a name lands.
   */
  useCopilotSurface({
    route: "/admin/tenants/{id}/feature-flags",
    title: "Feature flags",
    realm: "admin",
    fields: [],
    facts: [
      { key: "tenant_id", label: "Tenant id", value: tenantId },
      { key: "client", label: "Client", value: tenant?.name ?? "not read yet" },
      {
        key: "may_write",
        label: "May this operator change a flag",
        value: write.allowed ? "yes" : "no",
      },
      ...(flags.data
        ? flags.data.items.map((item) => ({
            key: `flag_${item.flag}`,
            label: `Flag ${item.flag}${item.declared ? "" : " (not declared in code)"}`,
            value: `${item.enabled ? "on" : "off"} — platform default ${
              item.platform_default === null ? "unset" : item.platform_default ? "on" : "off"
            }, this client's override ${
              item.override === null ? "none" : item.override ? "on" : "off"
            }`,
          }))
        : [
            {
              key: "flags",
              label: "The flag table",
              value: flags.error ? "could not be read" : "still loading",
            },
          ]),
    ],
    apply: noFill,
  });

  // The layout resolves the tenant before this page mounts; a render without it (a test
  // that mounts the page alone) paints nothing rather than a guess.
  if (!tenant) return null;

  return (
    <PageStack>
      <PageTop
        summary="Betas and debug views, for this client only. A change applies on their next request."
      />

      {/* VISIBLE AND VERBATIM: the person most likely to look for such a switch is the
          person on a support call being asked for one. The two other "what these are not"
          notes are explanation, so they sit behind the ⓘ. */}
      <Panel>
      <NoticeBox tone="neutral">
        <div className="flex items-start gap-1 text-meta">
          <p className="max-w-prose">
            <span className="font-semibold">Never a compliance control.</span> Nothing here
            can switch off the{" "}
            <Term id="dnc" audience="operator" />, calling hours, the
            disclosure line, the campaign review or{" "}
            <Term id="kyc" audience="operator" />{" "}
            for a client. Those checks are the law, so the answer to such a request is no.
          </p>
          <InfoTip label="What these flags are not">
            <p>
              Not the platform switches. Halting outbound calling, the load-shed mode and our
              own <Term id="tm" term="telemarketer" audience="operator" /> registration are
              global and live on{" "}
              <Link href="/admin/ops" className="font-medium underline">
                the operations screen
              </Link>
              .
            </p>
            <p>
              Not what this client pays for. Plan, included minutes and spend ceilings are a
              dated commercial agreement, on Commercials.
            </p>
          </InfoTip>
        </div>
      </NoticeBox>
      </Panel>

      {flags.error && (
        <Panel>
          <ProblemNotice error={flags.error} onRetry={() => flags.refetch()} />
        </Panel>
      )}

      {flags.isLoading ? (
        <Panel>
          <Skeleton rows={4} />
        </Panel>
      ) : !flags.data ? (
        /* The controls are WITHHELD rather than merely disabled: a write here replaces
           whatever is on file, so acting while the current state is unreadable can
           silently reverse a colleague's change — and nothing downstream would refuse it. */
        <Panel>
        <NoticeBox
          tone="warn"
          title="Cannot change a flag while the current state is unreadable"
        >
          <p className="mt-1 text-meta opacity-90">
            We could not read where this client stands. A change replaces whatever is on
            file, so making one now could undo a colleague&apos;s without anyone seeing it
            happen. Retry the read above; the controls come back with it.
          </p>
        </NoticeBox>
        </Panel>
      ) : flags.data.items.length === 0 ? (
        <Panel>
          <EmptyState message="This build has no feature flags, so there is nothing to configure here." />
        </Panel>
      ) : (
        <ul aria-label="Feature flags" className="flex flex-col gap-(--panel-gap,1.25rem)">
          {flags.data.items.map((flag) => (
            <FlagRow
              // Remounted only when the STORED position changes — an equal refetch keeps
              // the key, so a poll or a sibling write cannot wipe a reason an operator is
              // halfway through typing (react.dev/learn/you-might-not-need-an-effect).
              key={`${flag.flag}|${flag.override}|${flag.reason}`}
              flag={flag}
              set={set}
              setStatus={setFeedback.status}
              write={write}
            />
          ))}
        </ul>
      )}
    </PageStack>
  );
}

/**
 * One flag: what it does, the three facts behind its answer, and the control that moves
 * it. The reason and Save sit on the row because every write here — in either direction —
 * is audited with the operator's reason; the projection is one line and the rest is behind
 * an ⓘ.
 */
function FlagRow({
  flag,
  set,
  setStatus,
  write,
}: {
  flag: FeatureFlag;
  set: ReturnType<typeof useSetFeatureFlag>;
  /** The shared write's state; only the row being written shows it. */
  setStatus: FeedbackStatus;
  write: ReturnType<typeof useAdminAccess>;
}) {
  // `null` here is the OVERRIDE's absence, not "unknown" — the three-way choice the API
  // takes. It starts at whatever is on file, so the form opens describing the truth.
  const [position, setPosition] = useState<boolean | null>(flag.override);
  const [reason, setReason] = useState("");

  const draft: FeatureFlagIn = { enabled: position, reason };
  const blocked = flagBlockReason(draft, flag);
  const projected = projectedState(draft, flag);
  const result = set.data?.flag === flag.flag ? set.data : null;
  const dirty = position !== flag.override || reason !== "";
  useUnsavedGuard(dirty);
  const reasonId = `${flag.flag}-reason`;

  return (
    <li>
    <Section
      panel
      headingLevel={3}
      title={
        <span className="flex flex-wrap items-center gap-2">
          <MonoValue className="text-body font-semibold text-ink">{flag.flag}</MonoValue>
          {/* The answer itself, so a list of flags can be read without opening any of them. */}
          <StatusPill tone={flag.enabled ? "ok" : "neutral"}>{flag.enabled ? "On" : "Off"}</StatusPill>
          {!flag.declared && <StatusPill>Left over from an older release</StatusPill>}
          {flag.declared && flag.consumed_by === null && (
            <StatusPill tone="warn">Nothing reads this flag yet</StatusPill>
          )}
        </span>
      }
    >
      <div className="@container">
      <div className="grid gap-x-10 gap-y-5 @3xl:grid-cols-2">
      <div className="space-y-4">
        <div className="-mt-1.5">
          <p className="max-w-prose text-body text-ink-muted">
            {flag.description ??
              "This build no longer declares this flag, so nothing describes it and nothing reads it."}
          </p>
          {!flag.declared && (
            <p className="mt-1 text-meta text-ink-muted">
              This row is stored but no code reads it, so it changes nothing. Clearing it is
              safe and is how these are tidied up.
            </p>
          )}
          {flag.declared && flag.consumed_by === null && (
            <p className="mt-1 text-meta text-warn">
              The switch is real and the setting is stored, but no code consults it in this
              build — so turning it on changes nothing a client would notice.
            </p>
          )}
        </div>

      <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-meta sm:grid-cols-3">
        <div>
          <dt className="text-ink-muted">Platform default</dt>
          <dd className="mt-0.5 font-semibold text-ink">
            {flag.platform_default === null
              ? "— (not declared)"
              : flag.platform_default
                ? "On"
                : "Off"}
          </dd>
        </div>
        <div>
          <dt className="text-ink-muted">This client&apos;s override</dt>
          <dd className="mt-0.5 font-semibold text-ink">
            {flag.override === null ? "None — follows the default" : flag.override ? "On" : "Off"}
          </dd>
        </div>
        <div>
          <dt className="text-ink-muted">In effect</dt>
          <dd className="mt-0.5 font-semibold text-ink">
            {flag.enabled ? "On" : "Off"}
            <span className="ml-1 font-normal text-ink-muted">
              ({flag.source === "tenant_override" ? "from the override" : "from the default"})
            </span>
          </dd>
        </div>
        {flag.override !== null && (
          <div className="col-span-2 sm:col-span-3">
            <dt className="text-ink-muted">Why</dt>
            <dd className="mt-0.5 whitespace-pre-wrap text-ink">
              {flag.reason ?? "—"}
              {flag.set_at && (
                <span className="ml-1 text-ink-muted">· set {formatIST(flag.set_at)} IST</span>
              )}
            </dd>
          </div>
        )}
      </dl>
      </div>

      <form
        className="space-y-4"
        // No rule the browser can refuse here (only `maxLength`), and every refusal is
        // already written in our words beside the control.
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          if (blocked === null) set.mutate({ flag: flag.flag, ...draft });
        }}
      >
        <RestrictionNote reason={write.reason} />

        <RadioGroup
          label="This client's position"
          name={`${flag.flag}-position`}
          value={positionKey(position)}
          onChange={(next) => {
            setPosition(POSITIONS.find((option) => positionKey(option.value) === next)?.value ?? null);
            resetIfSettled(set);
          }}
          options={POSITIONS.map((option) => ({
            value: positionKey(option.value),
            label: option.label,
            hint: option.effect,
            disabled: !write.allowed,
          }))}
          disabled={!write.allowed}
        />

        <div className="flex flex-wrap items-end gap-3">
          <div className="min-w-0 flex-1 basis-64">
            <label htmlFor={reasonId} className={FIELD_LABEL}>
              Why
            </label>
            <input
              id={reasonId}
              maxLength={REASON_MAX}
              value={reason}
              disabled={!write.allowed}
              onChange={(event) => {
                setReason(event.target.value);
                resetIfSettled(set);
              }}
              placeholder="e.g. Beta trial, ticket 4471"
              className={FIELD}
            />
          </div>
          {/* The "Save this flag" name stays mounted while the button shows its own
              write's pending, saved or failed face. */}
          <ActionButton
            type="submit"
            // Filled only once there is something to save, so a page of flags is not a page of main buttons.
            variant={dirty ? "primary" : "secondary"}
            status={set.variables?.flag === flag.flag ? setStatus : "idle"}
            successLabel="Saved"
            disabled={blocked !== null || !write.allowed}
            // One write at a time: the cards share one mutation, and a second save would
            // take the screen's answer away from the first.
            waitingFor={
              set.isPending && set.variables?.flag !== flag.flag ? "Waiting for the other flag to save." : null
            }
          >
            Save this flag
          </ActionButton>
        </div>
        <div className={`${FIELD_HINT} flex items-start gap-1`}>
          <span>
            Required in both directions. No phone numbers and no transcript text.
            {dirty && projected.enabled !== null && (
              <>
                {" "}
                Afterwards: <span className="font-semibold text-ink">{projected.enabled ? "on" : "off"}</span>,{" "}
                {projected.source === "tenant_override"
                  ? "from this client's own override."
                  : "from the platform default."}
              </>
            )}
          </span>
          <InfoTip label="What saving does">
            <p>It applies on this client&apos;s next request; there is no cache to wait out.</p>
            <p>Restating what is already on file changes nothing.</p>
          </InfoTip>
        </div>
        {blocked && <p className="text-meta text-warn">{blocked}</p>}
      </form>
      </div>
      <div className="space-y-3 not-empty:mt-4">

      {set.error != null && result === null && set.variables?.flag === flag.flag && (
        <ProblemNotice error={set.error} />
      )}
      {result && (
        <SavedNote>
            {result.changed ? (
              <>
                Changed from <span className="font-medium">{result.before.enabled ? "on" : "off"}</span>{" "}
                to <span className="font-medium">{result.after.enabled ? "on" : "off"}</span>. It
                applies from this client&apos;s next request.
              </>
            ) : (
              <>
                Nothing changed. That is already what was on file.
              </>
            )}
        </SavedNote>
      )}
      </div>
      </div>
    </Section>
    </li>
  );
}
/**
 * The three positions, in the operator's words.
 *
 * "Follow the platform default" is a genuinely different choice from "off", not a tidier
 * spelling of it: it deletes the override, so the next change to the default reaches this
 * client. Presenting only on/off would make that choice unreachable from the console and
 * would leave a client silently pinned to a value nobody meant to pin them to.
 */
/** A position as the string a radio carries: on, off, or no override. */
function positionKey(value: boolean | null): string {
  return value === null ? "default" : value ? "on" : "off";
}

const POSITIONS: { value: boolean | null; label: string; effect: string }[] = [
  {
    value: true,
    label: "On for this client",
    effect: "An explicit override. Stays on even if the platform default changes.",
  },
  {
    value: false,
    label: "Off for this client",
    effect: "An explicit override. Stays off even if the platform default changes.",
  },
  {
    value: null,
    label: "Follow the platform default",
    effect: "Clears the override, so a future change to the default reaches this client.",
  },
];
