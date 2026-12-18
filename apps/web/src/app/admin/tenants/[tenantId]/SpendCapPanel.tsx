"use client";

import { formatBillingMonth } from "@/lib/billingMonth";
import { InfoTip } from "@/components/console/infoTip";
import Link from "next/link";
import { useState } from "react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { Section, TEXT_ACTION } from "@/components/console/section";
import { StatusPill } from "@/components/console/statusPill";
import { SettingRow, SettingRows } from "@/components/console/settingRow";
import {
  Disclosure,
  FIELD,
  FIELD_LABEL,
  NoticeBox,
  ProblemNotice,
  RestrictionNote,
  Skeleton,
  formatCount,
  formatINRExact,
} from "@/components/ui";
import { useAdminAccess } from "@/app/admin/access";
import { useCaps } from "@/lib/api/caps";
import { useRecomputeSpendCap, viewAsSession } from "@/lib/api/admin";


/**
 * The spend cap that is stopping this client's outbound dialling, and the one control
 * that clears it — `POST /v1/ops/tenants/{id}/spend-cap/recompute`.
 *
 * ## Why this lives here and not on /admin/ops
 *
 * It was the fourth operator endpoint with no path in the console, and the only one on
 * that list that names a TENANT: the route puts the tenant in its path and binds its
 * step-up confirmation to that tenant id, precisely so a header captured for one client
 * cannot be replayed against another (`spend_cap_confirmation`, `ops/routes.py`). Putting
 * it on the platform screen would mean a picker — a uuid or a dropdown, with no client's
 * name, no ceiling and no counters beside it, which is `runbooks/calls-stopped.md` §2's
 * curl in a nicer font and with the same failure available: the right button pressed for
 * the wrong client. Here, the operator is already looking at the account they mean, at
 * the ceilings that decide the answer, having arrived from the directory row badged
 * "capped" or from the runbook, which now names this screen.
 *
 * ## Where the flag is read from, which is not the obvious place
 *
 * `TenantSummary.capped` is already in hand on this screen and is NOT the state this
 * control moves. It is `SELECT capped FROM spend_state LIMIT 1` with no month predicate
 * (`admin/service.py`), while the compliance gate asks `spend_capped()`, which treats a
 * row stamped with a CLOSED month as no cap at all. So a tenant capped in July shows
 * `capped: true` on the directory in August while nothing is actually refusing their
 * dials. `CapsOut.capped` comes from `read_spend_counters`, which applies the same month
 * test as the gate — so that is the flag rendered here, and the directory's is reported
 * as the disagreement it is when the two differ.
 *
 * Read through impersonation (`billing:read`, non-mutating, so D-22 allows it and there
 * is no admin-realm twin of this read), WRITTEN through the admin surface with the tenant
 * in the path — the same split as KYC.
 *
 * ## No cap state, no control
 *
 * A failed caps read renders the failure and NOTHING ELSE. The ops screen's rule, applied
 * where it belongs: this button's whole subject is a flag, and a screen that offered it
 * over an unreadable one would let an operator "release" a client who was never capped
 * and report success to them.
 */
export function SpendCapPanel({
  tenantId,
  slug,
  directoryCapped,
}: {
  tenantId: string;
  slug: string;
  directoryCapped: boolean;
}) {
  const caps = useCaps(viewAsSession(slug));
  const recompute = useRecomputeSpendCap(tenantId);
  const recomputeFeedback = useActionFeedback(recompute, { errorDisplay: "inline" });
  // `ops:manage`, not `admin:tenants` — this is the one control on this screen whose route
  // lives under `/v1/ops`, and only `superadmin` holds it (core/rbac.py). Gating it with
  // the panel's neighbours would offer an `operator` a button whose only outcome is a 403.
  const write = useAdminAccess("ops:manage", "recompute a client's spend cap");
  const [confirm, setConfirm] = useState("");

  const data = caps.data;
  const ready = confirm === "RECOMPUTE";

  return (
    <Section
      panel
      headingLevel={3}
      title="Spend cap"
      action={data ? <StatusPill tone={data.capped ? "stop" : "ok"}>{data.capped ? "Capped" : "Not capped"}</StatusPill> : undefined}
    >
      {caps.error ? (
        <>
          <p className="mb-3 text-body text-ink-muted">
            The cap state could not be read, so nothing is offered here.
          </p>
          <ProblemNotice error={caps.error} onRetry={() => caps.refetch()} />
        </>
      ) : caps.isLoading || !data ? (
        <Skeleton rows={3} />
      ) : (
        <div className="space-y-4">
          <NoticeBox
            tone={data.capped ? "stop" : "ok"}
            title={
              data.capped
                ? "Outbound calling is STOPPED for this client by the spend cap"
                : "Not capped. The spend cap is not stopping this client"
            }
          >
            <p className="mt-1">
              {data.capped
                ? "Outgoing calls are refused. Incoming calls carry on."
                : "Other blockers are under Compliance, on Before their first call."}
            </p>
            {/* The two flags come from different predicates and CAN disagree; when they
                do, the reason is almost always a row still stamped with a closed billing
                month. Saying so turns a confusing screen into a diagnosis. */}
            {directoryCapped !== data.capped && (
              <p>
                The client directory says {directoryCapped ? "capped" : "not capped"}, which disagrees.
                Usually a row left from a closed month.{" "}
                <InfoTip label="the directory badge">
                  The badge reads the flag without checking its billing month; this panel applies
                  the gate&apos;s month test. The recompute below writes nothing for such a row.
                </InfoTip>
              </p>
            )}
          </NoticeBox>

          {/* MONEY AS STRINGS. Every rupee field here is an exact decimal the API sent as
              text (hard rule 7); `formatINRExact` groups the digits and never parses them. */}
          <SettingRows>
            <CapFact
              label={`Spent · ${formatBillingMonth(data.month)}`}
              value={formatINRExact(data.spend_used_inr)}
              note={
                data.trial_active
                  ? `${data.minutes_used} minutes, free trial: no rupees count against the cap`
                  : `${data.minutes_used} minutes`
              }
            />
            <CapFact
              label="Ceiling in force"
              value={formatINRExact(data.effective_cap_spend_inr)}
              note={
                data.effective_cap_minutes === null
                  ? "no minute ceiling"
                  : `${formatCount(data.effective_cap_minutes)} minutes`
              }
            />
            <CapFact
              label="Our ceiling (the plan's)"
              value={formatINRExact(data.plan_cap_spend_inr)}
              note={
                data.plan_cap_minutes === null
                  ? "no minute ceiling"
                  : `${formatCount(data.plan_cap_minutes)} minutes`
              }
              edit={{
                href: `/admin/tenants/${tenantId}/commercials`,
                label: "Change on Commercials",
              }}
            />
            {/* Theirs, and only they can move it — the one line that decides whether this
                button can help at all. NO edit link, deliberately: this column is the
                client's own instruction to stop them at a figure, and the operator
                console has no route that writes it (see `billing/cap_routes.py`). A link
                here would promise a control that does not exist. */}
            <CapFact
              label="Their own ceiling"
              value={formatINRExact(data.client_cap_spend_inr)}
              note={
                data.client_cap_minutes === null
                  ? "no minute ceiling"
                  : `${formatCount(data.client_cap_minutes)} minutes`
              }
            />
          </SettingRows>

          {recompute.error && <ProblemNotice error={recompute.error} />}

          {/* The SERVER's before/after and the numbers that decided it. `capped: true`
              after a recompute is the route working, so it is rendered as an explanation
              rather than as a failure. */}
          {recompute.data && (
            <NoticeBox
              tone={recompute.data.capped ? "warn" : "ok"}
              title={
                recompute.data.capped
                  ? "Recomputed. This client is still capped"
                  : recompute.data.capped_before
                    ? "Recomputed. The cap is released"
                    : "Recomputed. This client was not capped and still is not"
              }
            >
              <p className="mt-1">
                {recompute.data.capped
                  ? `They have spent ${formatINRExact(recompute.data.spend_used_inr)} of ${formatINRExact(
                      recompute.data.effective_cap_spend_inr,
                    )} this month, so the ceiling in force is still the smaller number. Raise it (or ask them to raise theirs, if the effective ceiling is the client's) and run this again.`
                  : "Their next dial is allowed. Campaigns pick up at the next dispatch tick."}
              </p>
            </NoticeBox>
          )}

          <Disclosure
            variant="inline"
            headingLevel={4}
            title="Recompute the cap"
            // Open where it can be the next step: a client this stops, or two flags that disagree.
            defaultOpen={data.capped || directoryCapped !== data.capped}
            className="border-t border-line pt-1"
          >
          <form
            className="space-y-4"
            // A typed confirmation is the only gate and it is not a rule about an answer,
            // so there is nothing for `useFormValidation` to word. `noValidate` all the
            // same, so a rule added later cannot be answered by the browser.
            noValidate
            onSubmit={(e) => {
              e.preventDefault();
              recompute.mutate(undefined, { onSuccess: () => setConfirm("") });
            }}
          >
            {/* WHAT IT DOES AND WHAT IT CANNOT DO, before the click. The second half is
                what stops this being read as an "un-cap" button. */}
            <div className="text-body">
              <div className="min-w-0">
                <p className="text-body font-semibold text-ink">
                  This client only — it re-derives the flag, it does not lift the cap
                </p>
                <p className="mt-1 text-ink-muted">
                  Re-checks this month&apos;s metered usage against today&apos;s ceiling; a
                  client still over it stays stopped, so raise the ceiling first. Never moves
                  a counter, touches another client, and never affects inbound calls.
                </p>
              </div>
            </div>

            <label className="block">
              <span className={FIELD_LABEL}>Type RECOMPUTE to confirm</span>
              <input
                value={confirm}
                onChange={(e) => setConfirm(e.target.value)}
                disabled={!write.allowed}
                placeholder="RECOMPUTE"
                className={`${FIELD} font-mono`}
              />
            </label>

            <div>
              <ActionButton
                type="submit"
                variant="secondary"
                status={recomputeFeedback.status}
                pendingLabel="Recomputing…"
                successLabel="Recomputed"
                disabled={!write.allowed || !ready}
              >
                Recompute this client&apos;s spend cap
              </ActionButton>
            </div>

            <RestrictionNote reason={write.reason} />
          </form>
          </Disclosure>
        </div>
      )}
    </Section>
  );
}

/** One cap figure with the minute ceiling that goes with it — rupees and minutes are two
 * ceilings, and `LEAST` is taken over each independently. */
function CapFact({
  label,
  value,
  note,
  edit,
}: {
  label: string;
  value: string;
  note: string;
  /**
   * Where an operator changes this number, when it is one they may change.
   *
   * The panel already tells them to "raise the ceiling first if that is the fix" and
   * never said WHERE — a dead end in the middle of the instruction. Only OUR ceiling
   * gets one: the client's own is theirs to move (`PUT /v1/billing/caps` is client-realm
   * and stays that way), and offering a link there would promise a control this console
   * does not have.
   */
  edit?: { href: string; label: string };
}) {
  return (
    <SettingRow
      label={label}
      value={
        <span className="tabular-nums">
          <span className="font-semibold">{value}</span>
          <span className="ml-2 text-meta text-ink-muted">{note}</span>
        </span>
      }
      action={
        edit ? (
          <Link href={edit.href} className={TEXT_ACTION}>
            {edit.label}
          </Link>
        ) : undefined
      }
    />
  );
}
